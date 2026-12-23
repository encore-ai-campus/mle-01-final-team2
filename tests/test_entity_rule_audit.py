"""엔티티 식별·단위·기준일·3값 논리의 계약 검증. 실제 외부 모델이나 DB를 부르지 않는다."""
import itertools
import random
import unittest
from datetime import date

from tools.graphrag import concept_aliases as aliases
from tools.graphrag.evaluator import (
    SAT, UNSAT, UNK, Profile, evaluate_gold_condition, evaluate_notice, evaluate_tree, region_match,
)
from tools.graphrag.gold_bridge import to_condition
from tools.graphrag.label_eval import resolve_region
from tools.graphrag.orgs import org_index, org_key
from tools.graphrag.regions import RegionGraph


def leaf(cid):
    return {'node_type': 'CONDITION_REF', 'condition_id': cid}


def group(op, *kids):
    return {'node_type': 'LOGICAL_GROUP', 'operator': op, 'children': list(kids)}


def condition(cid, attribute, value, **extra):
    return {'cond_id': cid, 'attribute': attribute, 'value': value, 'gold': True, **extra}


class NormalizationContractTest(unittest.TestCase):
    def test_distinct_branch_and_prefix_names(self):
        rng = random.Random(612041)
        for _ in range(100):
            name = '연구지원센터' + str(rng.randrange(100000, 999999))
            names = [name] + [name+'원'] * rng.randrange(1, 15)
            index = org_index(names)
            self.assertNotEqual(index[name]['org_id'], index[name+'원']['org_id'])
            self.assertNotEqual(org_key(name+'(NX)'), org_key(name+'(QZ)'))

    def test_verified_alias_and_typographic_equivalence(self):
        self.assertEqual(org_key('한국과학기술연구원(KIST)'), org_key('KIST'))
        self.assertEqual(org_key('다온ㆍ센터'), org_key('다온·센터'))
        self.assertNotEqual(org_key('다온센터(KIST)'), org_key('다온센터'))

    def test_open_lists_not_exact_entities(self):
        for text in ['전문·과학·기술 서비스업 등', '등록 어업인 등', '전문과학기술서비스업등']:
            self.assertIsNone(aliases.resolve(text), text)
        self.assertEqual(aliases.resolve('전문·과학·기술 서비스업'), 'INDUSTRY:전문, 과학 및 기술 서비스업')

    def test_aliases_target_existing_concepts(self):
        from tools.graphrag.concepts_laws import concepts
        ids = {n['concept_id'] for n in concepts()[0]}
        self.assertFalse(set(aliases.index().values()) - ids)


class RegionContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rg = RegionGraph()

    def test_conflicting_or_unknown_parent_not_discarded(self):
        self.assertEqual(resolve_region('서울특별시 광양시'), (None, True))
        self.assertEqual(resolve_region('존재하지않는도 수원시'), (None, True))

    def test_unknown_codes_not_definite_failures(self):
        self.assertEqual(region_match('REGION:UNKNOWN', ['REGION:1100000000'], self.rg)[0], UNK)
        self.assertEqual(region_match('REGION:1100000000', ['REGION:UNKNOWN'], self.rg)[0], UNK)

    def test_complete_administrative_names_from_dictionary(self):
        # 계층 사전의 부모 체인으로 이름을 만들며, 정답은 문자열 매처의 출력에서 가져오지 않는다.
        for rid, node in self.rg.nodes.items():
            if node['level'] not in {'SIDO', 'SIGUNGU', 'GU'}:
                continue
            names, current = [], rid
            while current in self.rg.nodes and self.rg.nodes[current]['level'] in {'SIDO', 'SIGUNGU', 'GU'}:
                names.append(self.rg.nodes[current]['name'])
                current = self.rg.nodes[current].get('parent_region_id')
            if len(names) > 1:
                self.assertEqual(resolve_region(' '.join(reversed(names))), (rid, False), rid)

    def test_unreviewed_groups_consistent_for_body_conditions(self):
        found = 0
        for rid in self.rg.nodes:
            for target in self.rg.ancestors(rid):
                if not self.rg.is_unreviewed(target):
                    continue
                c = condition('r', 'region', {'concept_ids': [target], 'labels': [self.rg.name(target)], 'unresolved': []})
                self.assertEqual(evaluate_gold_condition(c, Profile(region=rid), self.rg).status, UNK)
                found += 1
        self.assertGreater(found, 0)


class EligibilityContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rg = RegionGraph()

    def test_certification_identity_not_substring(self):
        positive = condition('cert', 'certification', {'labels': ['기업부설연구소 인정서']})
        self.assertEqual(evaluate_gold_condition(positive, Profile(certifications=['기업부설연구소']), self.rg).status, SAT)
        # 화면에서 고를 수 없는 표기는 부분 일치로 충족되지 않고 모름이다(2026-12-23)
        c = condition('cert', 'certification', {'labels': ['비벤처기업']})
        self.assertEqual(evaluate_gold_condition(c, Profile(certifications=['벤처기업']), self.rg).status, UNK)
        for want, have in [('벤처기업', '예비벤처기업'), ('사회적기업', '예비사회적기업'), ('기업부설연구소', '기업부설연구소 미보유')]:
            c = condition('cert', 'certification', {'labels': [want]})
            self.assertEqual(evaluate_gold_condition(c, Profile(certifications=[have]), self.rg).status, UNSAT)
        self.assertEqual(evaluate_gold_condition(positive, Profile(), self.rg).status, UNK)
        self.assertEqual(evaluate_gold_condition(positive, Profile(certifications=[]), self.rg).status, UNSAT)

    def test_sme_invalid_facts_not_truthy_or_prefix_matches(self):
        from tools.graphrag.definition_rules import evaluate_sme, sme_rule
        rule = sme_rule()
        valid = {'main_industry_ksic': 'C10', 'avg_sales_eok': 1, 'total_assets_eok': 1,
                 'independence_ok': True, 'disclosure_group_member': False}
        self.assertEqual(evaluate_sme(rule, valid)['status'], SAT)
        for field, values in {
            'main_industry_ksic': ['C10-invalid', 'C10아무문자', [], True],
            'avg_sales_eok': ['1', float('nan'), float('inf'), -1, True],
            'total_assets_eok': ['1', float('nan'), -1, True],
            'independence_ok': ['false', 'true', 1, []],
            'disclosure_group_member': ['false', 'true', 0, []],
        }.items():
            for value in values:
                self.assertEqual(evaluate_sme(rule, {**valid, field: value})['status'], UNK, (field, value))
        grace = {**valid, 'total_assets_eok': 100000, 'in_grace_period': True}
        self.assertEqual(evaluate_sme(rule, {**grace, 'disclosure_group_member': 'false'})['status'], UNK)
        self.assertEqual(evaluate_sme(rule, {**grace, 'disclosure_group_member': True})['status'], UNSAT)

    def test_rule_cache_tracks_file_identity_creation_update_and_corruption(self):
        import json
        import tempfile
        from pathlib import Path
        from tools.graphrag.definition_rules import load_rule, sme_rule
        valid = sme_rule()
        with tempfile.TemporaryDirectory() as directory:
            a, b = Path(directory)/'a.json', Path(directory)/'b.json'
            self.assertIsNone(load_rule(path=a))
            a.write_text(json.dumps({'DEF:중소기업': {**valid, 'version': 1}}), encoding='utf-8')
            b.write_text(json.dumps({'DEF:중소기업': {**valid, 'version': 2}}), encoding='utf-8')
            self.assertEqual(load_rule(path=a)['version'], 1)
            self.assertEqual(load_rule(path=b)['version'], 2)
            a.write_text(json.dumps({'DEF:중소기업': {**valid, 'version': 123}}), encoding='utf-8')
            self.assertEqual(load_rule(path=a)['version'], 123)
            a.write_text('{', encoding='utf-8')
            self.assertIsNone(load_rule(path=a))

    def test_month_is_not_interpreted_as_year(self):
        raw = {'gold_condition_id': 'a', 'condition_type': 'ELIGIBILITY', 'field': 'BUSINESS_AGE',
               'operator': 'LTE', 'value': 6, 'unit': 'MONTH', 'source_field': 'test',
               'raw_text': '창업 6개월 이내', 'review_status': 'VERIFIED'}
        c = to_condition(raw, 'SYN:1', resolve_region)
        self.assertTrue(c['value'].get('unsupported'))
        self.assertEqual(evaluate_gold_condition(c, Profile(business_age_years=2), self.rg).status, UNK)

    def test_nonfinite_and_reversed_bounds_not_compared(self):
        raw = {'gold_condition_id': 'a', 'condition_type': 'ELIGIBILITY', 'field': 'EMPLOYEE_COUNT',
               'operator': 'LTE', 'value': float('nan'), 'unit': 'PERSON', 'source_field': 'test',
               'raw_text': '합성', 'review_status': 'VERIFIED'}
        self.assertTrue(to_condition(raw, 'SYN:1', resolve_region)['value'].get('unsupported'))
        raw.update(operator='BETWEEN', value=[10, 3])
        self.assertTrue(to_condition(raw, 'SYN:1', resolve_region)['value'].get('unsupported'))

    def test_field_unit_and_label_types_must_agree(self):
        raw = {'gold_condition_id': 'a', 'condition_type': 'ELIGIBILITY', 'field': 'EMPLOYEE_COUNT',
               'operator': 'LTE', 'value': 3, 'unit': 'YEAR', 'source_field': 'test',
               'raw_text': '합성', 'review_status': 'VERIFIED'}
        self.assertTrue(to_condition(raw, 'SYN:1', resolve_region)['value'].get('unsupported'))
        raw.update(field='CERTIFICATION', operator='IN', unit=None)
        for value in [True, 3, {'label': '벤처기업'}, ['벤처기업', 3]]:
            raw['value'] = value
            self.assertTrue(to_condition(raw, 'SYN:1', resolve_region)['value'].get('unsupported'), value)

    def test_explicit_reference_day_used(self):
        c = condition('a', 'business_age', {'op': 'LT', 'value': 3, 'unit': 'YEAR'},
                      reference_date_type='SPECIFIC_DATE', reference_date='2031-01-01')
        profile = Profile(business_start_date=date(2030, 1, 1))
        self.assertEqual(evaluate_gold_condition(c, profile, self.rg, refs=[date(2040, 1, 1)]).status, SAT)
        c['reference_date'] = None
        self.assertEqual(evaluate_gold_condition(c, profile, self.rg).status, UNK)

    def test_publication_and_application_reference_day(self):
        p = Profile(business_start_date=date(2030, 1, 1))
        notice = {'published_at': '2031-01-01T00:00:00', 'application_start': '2034-01-01', 'deadline': '2035-01-01'}
        for kind, expected in [('PUBLICATION_DATE', SAT), ('APPLICATION_START', UNSAT), ('APPLICATION_END', UNSAT), ('RULE', UNK)]:
            c = condition('a', 'business_age', {'op': 'LT', 'value': 3, 'unit': 'YEAR'}, reference_date_type=kind)
            self.assertEqual(evaluate_gold_condition(c, p, self.rg, notice=notice).status, expected)

    def test_future_dates_not_accepted_as_negative_age(self):
        for attribute, profile in [('business_age', Profile(business_start_date=date(2040, 1, 1))),
                                   ('founder_age', Profile(birth_date=date(2040, 1, 1)))]:
            c = condition('a', attribute, {'op': 'LTE', 'value': 30, 'unit': 'YEAR'})
            self.assertEqual(evaluate_gold_condition(c, profile, self.rg, refs=[date(2030, 1, 1)]).status, UNK)

    def test_assumed_multiple_condition_logic_does_not_grant_eligibility(self):
        conditions = [condition(cid, 'business_age', {'op': 'LT', 'value': value, 'unit': 'YEAR'})
                      for cid, value in [('a', 3), ('b', 7)]]
        notice = {'notice_id': 'SYN:2', 'text_requirements': 'reviewed', 'conditions': [], 'gold_requirements': [
            {'req_id': 'R', 'logic_basis': 'assumed', 'logic_tree': group('AND', leaf('a'), leaf('b')), 'conditions': conditions}]}
        # The missing relation is not proof of AND, even when every atom is individually hard.
        # Only explicit independent_required provenance can fail closed in this group.
        for age, expected in [(1, 'NEEDS_CHECK'), (5, 'NEEDS_CHECK'), (10, 'NEEDS_CHECK')]:
            self.assertEqual(evaluate_notice(notice, Profile(business_age_years=age), self.rg,
                                             today=date(2030, 1, 1))['verdict'], expected)

    def test_mixed_strength_requires_hard_failure_proof(self):
        hard = condition('h', 'business_age', {'op': 'LTE', 'value': 5, 'unit': 'YEAR'})
        soft = condition('s', 'certification', {'labels': ['벤처기업']})
        notice = {'notice_id': 'SYN:1', 'text_requirements': 'reviewed', 'conditions': [], 'gold_requirements': []}
        for op, profile, expected in [
            ('AND', Profile(business_age_years=1, certifications=[]), 'NEEDS_CHECK'),
            ('AND', Profile(business_age_years=10, certifications=['벤처기업']), 'NOT_ELIGIBLE'),
            ('OR', Profile(business_age_years=10, certifications=[]), 'NEEDS_CHECK'),
            ('OR', Profile(business_age_years=1, certifications=[]), 'ELIGIBLE'),
        ]:
            notice['gold_requirements'] = [{'req_id': 'R', 'logic_tree': group(op, leaf('h'), leaf('s')),
                                          'logic_basis': 'explicit', 'conditions': [hard, soft]}]
            self.assertEqual(evaluate_notice(notice, profile, self.rg, today=date(2035, 1, 1))['verdict'], expected)

    def test_truth_tables_against_boolean_completions(self):
        # 각 잎은 독립이다. 모르는 값을 참·거짓 두 경우로 확장해 참조 결과를 구한다.
        trees = [group('AND', leaf('a'), leaf('b')), group('OR', leaf('a'), leaf('b')),
                 group('NOT', group('OR', leaf('a'), leaf('b'))),
                 group('OR', group('AND', leaf('a'), leaf('b')), leaf('c'))]
        def boolean(node, values):
            if node['node_type'] == 'CONDITION_REF':
                return values[node['condition_id']]
            children = [boolean(ch, values) for ch in node['children']]
            return not children[0] if node['operator'] == 'NOT' else (all(children) if node['operator'] == 'AND' else any(children))
        for tree in trees:
            for statuses in itertools.product([SAT, UNSAT, UNK], repeat=3):
                options = [[True, False] if s == UNK else [s == SAT] for s in statuses]
                results = {boolean(tree, dict(zip('abc', values))) for values in itertools.product(*options)}
                expected = SAT if results == {True} else UNSAT if results == {False} else UNK
                self.assertEqual(evaluate_tree(tree, dict(zip('abc', statuses))), expected)
