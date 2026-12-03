"""읽기 검사 이후 공고 검색에 서비스의 모집 중 범위를 강제한다.

일반 Cypher 파서가 아니다. 현재 프롬프트가 쓰는 최상위 MATCH/WHERE를 다루며,
중첩 조회 등 안전하게 범위를 붙일 수 없는 구문은 실행하지 않고 재생성을 요청한다.
"""
import re

LITERALS = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")
CLAUSES = re.compile(r"\b(?:OPTIONAL\s+MATCH|MATCH|WHERE|WITH|RETURN|UNWIND|ORDER\s+BY|LIMIT|SKIP)\b", re.I)
NODE = re.compile(r"\(\s*(?P<var>[A-Za-z_]\w*)?\s*(?P<labels>(?::\s*[A-Za-z_]\w*)*)\s*(?P<props>\{[^{}]*\})?\s*\)")
NOTICE_PROP = re.compile(r"\b([A-Za-z_]\w*)\s*\.\s*(?:notice_id|is_open|deadline)\b", re.I)
EDGE = re.compile(r"\s*(?P<back><)?-\s*\[(?P<body>[^\]]*)\]\s*-(?P<forward>>)?\s*\Z")
NOTICE_SOURCE_RELS = {"ANNOUNCED_BY", "EXECUTED_BY", "IN_SUPPORT_CATEGORY", "TARGETS_REGION", "HAS_REQUIREMENT"}
NON_NOTICE_RELS = {"HAS_CONDITION", "ABOUT", "WITHIN", "MEMBER_OF", "SUCCEEDED_BY", "IS_A", "DEFINED_BY", "CITES_LAW", "PART_OF"}


def scope_current_notices(query: str, *, has_reference: bool = False, include_closed: bool = False) -> tuple[str, bool]:
    """(실행할 쿼리, 범위 추가 여부). 지목한 공고는 상세 조회를 위해 제외하고 나머지 공고만 제한한다."""
    if include_closed:
        return query, False
    masked = LITERALS.sub(lambda m: " " * len(m.group()), query)
    depth, levels = 0, []
    for ch in masked:
        levels.append(depth)
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if depth < 0:
            raise ValueError("UNBALANCED_SCOPE")
    if depth:
        raise ValueError("UNBALANCED_SCOPE")
    all_marks = list(CLAUSES.finditer(masked))
    if any(m.group().upper().endswith("MATCH") and levels[m.start()] for m in all_marks):
        raise ValueError("NESTED_MATCH_SCOPE")
    marks = [m for m in all_marks if not levels[m.start()]]
    notice_vars = set(NOTICE_PROP.findall(masked))
    known_vars = {n['var'] for n in NODE.finditer(masked) if n['labels'] and n['var']}
    # 관계의 출발점은 공고, 도착점은 기관·지원분야·지역이다.
    all_nodes = list(NODE.finditer(masked))
    for left, right in zip(all_nodes, all_nodes[1:]):
        edge = EDGE.fullmatch(masked[left.end():right.start()])
        if edge:
            types = set(re.findall(r"[A-Z][A-Z_]+", edge['body']))
            if types and types <= NOTICE_SOURCE_RELS and (edge['back'] or edge['forward']):
                source, target = (right, left) if edge['back'] else (left, right)
                if source['var']:
                    notice_vars.add(source['var'])
                if target['var']:
                    known_vars.add(target['var'])
            elif types and types <= NON_NOTICE_RELS:
                known_vars.update(n['var'] for n in (left, right) if n['var'])
    patches, scoped = [], False
    serial = 0
    reference_vars = set()
    for i, mark in enumerate(marks):
        if mark.group().upper() == 'WITH':
            end = marks[i + 1].start() if i + 1 < len(marks) else len(query)
            fields = [re.sub(r'^DISTINCT\s+', '', f.strip(), flags=re.I)
                      for f in masked[mark.end():end].split(',')]
            next_refs = set(reference_vars) if '*' in fields else set()
            for field in fields:
                projection = re.fullmatch(r'([A-Za-z_]\w*)(?:\s+AS\s+([A-Za-z_]\w*))?', field, re.I)
                if projection and projection[1] in reference_vars:
                    next_refs.add(projection[2] or projection[1])
            reference_vars = next_refs
        if not mark.group().upper().endswith("MATCH"):
            continue
        end = marks[i + 1].start() if i + 1 < len(marks) else len(query)
        body = masked[mark.end():end]
        nodes = list(NODE.finditer(body))
        predicates = []
        for node in nodes:
            props = node['props'] or ''
            labels = re.findall(r"[A-Za-z_]\w*", node['labels'])
            var = node['var']
            if not labels and var not in known_vars and var not in notice_vars:
                raise ValueError('UNCLASSIFIED_NODE_SCOPE')
            is_notice = 'Notice' in labels or bool(re.search(r"\bnotice_id\s*:", props)) or var in notice_vars
            if not is_notice:
                continue
            # 상세 화면이 넘긴 참조 ID만 예외다. 모델이 임의로 쓴 다른 ID는 예외로 만들지 않는다.
            if has_reference and re.search(r"\bnotice_id\s*:\s*\$notice_id\b", props):
                if var:
                    reference_vars.add(var)
                continue
            if var in reference_vars:
                continue
            if var is None:
                while True:
                    var = f'__scope_notice_{serial}'
                    serial += 1
                    if not re.search(rf"\b{var}\b", masked):
                        break
                pos = mark.end() + node.start() + 1
                patches.append((pos, pos, var))
            predicates.append(f"({var}.is_open = true AND ({var}.deadline IS NULL OR {var}.deadline >= $today))")
        # 명시적인 Notice 패턴을 읽지 못했다면 아무 제한 없이 실행하지 않는다.
        covered = [False] * len(body)
        for node in nodes:
            covered[node.start():node.end()] = [True] * (node.end() - node.start())
        if any(not covered[m.start()] for m in re.finditer(r"\bNotice\b", body)):
            raise ValueError("UNSUPPORTED_NOTICE_SCOPE")
        if not predicates:
            continue
        guard = ' AND '.join(dict.fromkeys(predicates))
        if i + 1 < len(marks) and marks[i + 1].group().upper() == 'WHERE':
            where = marks[i + 1]
            where_end = marks[i + 2].start() if i + 2 < len(marks) else len(query)
            old = query[where.end():where_end].strip()
            patches.append((where.start(), where_end, f'WHERE ({old}) AND {guard}\n'))
        else:
            patches.append((end, end, f'\nWHERE {guard}\n'))
        scoped = True
    for start, end, replacement in sorted(patches, reverse=True):
        query = query[:start] + replacement + query[end:]
    return query, scoped
