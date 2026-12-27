"use client";

// 통합공고와 세부사업(F6.3), 정정·연장·재공고·추가 모집 연결(F6.4). 포털이 준 연결이 아니라 데이터에 적힌 값으로 이은 것이라
// 어떻게 알았는지를 함께 적는다. 규칙은 api/services/notice_links.py
import Link from "next/link";
import { safeUrl } from "@/lib/labels";
import { DdayBadge } from "./NoticeBits";

type Item = { notice_id: string; title: string; deadline?: string | null; d_day?: number | null; is_open?: boolean };
type Linked = Item & { kind: string };
export type Links = {
  mark?: string | null;
  previous?: Linked | null;
  following?: Linked | null;
  same_as?: Linked | null;
  is_umbrella?: boolean;
  parent?: Linked | null;
  children?: Item[];
  program_name?: string | null;
  program_total?: number;
  program_open?: number;
  program_items?: Item[];
  edited_on?: string | null;
};

const KIND: Record<string, string> = { CORRECTED: "정정·변경 공고", EXTENDED: "기간 연장 공고", REPOSTED: "재공고", ADDITIONAL: "추가 모집 공고" };

function NoticeLine({ n }: { n: Item }) {
  return (
    <>
      <Link href={`/notices/${encodeURIComponent(n.notice_id)}`}>{n.title}</Link>{" "}
      {n.is_open ? (
        <>
          <span className="muted">{n.deadline ? `마감 ${n.deadline}` : "마감일 원문 확인"}</span> <DdayBadge deadline={n.deadline} dDay={n.d_day} />
        </>
      ) : (
        <span className="ex-badge">마감</span>
      )}
    </>
  );
}

export function NoticeLinks({ links, detailUrl }: { links: Links; detailUrl?: string | null }) {
  const { mark, previous, following, same_as: sameAs, parent, children = [], program_name: program, program_items: items = [] } = links;
  const total = links.program_total ?? 0;
  const open = links.program_open ?? 0;
  const orphan = mark && KIND[mark] && !previous && !following; // 표시는 있는데 앞 공고를 못 찾았다
  const revised = previous || following || sameAs || orphan;
  if (!revised && !links.is_umbrella && !parent && !links.edited_on && !(program && total > 0)) return null;
  return (
    <section className="panel" aria-label="이어진 공고">
      <h2>이어진 공고</h2>
      {following && (
        <div className="banner">
          이 공고 뒤에 <b>{KIND[following.kind] ?? "다음 공고"}</b>가 나왔습니다. 신청 전에 그 공고를 먼저 확인하세요.
          <div>
            <NoticeLine n={following} />
          </div>
        </div>
      )}
      {sameAs && (
        <div className="banner">
          같은 공고가 다른 번호로 다시 올라와 있습니다. 목록에는 아래 공고가 보입니다.
          <div>
            <NoticeLine n={sameAs} />
          </div>
        </div>
      )}
      {previous && (
        <p>
          이 공고는 <b>{KIND[previous.kind] ?? "이어진 공고"}</b>입니다. 앞 공고: <NoticeLine n={previous} />
        </p>
      )}
      {orphan && (
        <p>
          제목에 <b>{KIND[mark]}</b>라고 적혀 있지만, 앞 공고는 저희 자료에서 찾지 못했습니다. 바뀐 내용은{" "}
          {detailUrl ? (
            <a href={safeUrl(detailUrl)} target="_blank" rel="noreferrer">
              공고 원문
            </a>
          ) : (
            "공고 원문"
          )}
          에서 확인하세요.
        </p>
      )}
      {links.edited_on && <p>포털에 올라온 뒤 {links.edited_on}에 고쳐진 기록이 있습니다. 예전에 본 공고라면 원문을 다시 확인하세요.</p>}
      {(previous || following) && (
        <div className="muted">같은 포털에서 기관과 제목이 같고, 뒤 공고 제목에 표시가 있어 이었습니다. 무엇이 바뀌었는지는 원문에서 확인하세요.</div>
      )}
      {parent && (
        <p>
          <b>통합 공고</b>에 들어 있는 세부사업입니다. 통합 공고: <NoticeLine n={parent} />
        </p>
      )}
      {links.is_umbrella && (
        <p>
          세부사업 여러 개를 한 번에 알리는 <b>통합 공고</b>입니다. 세부사업마다 대상과 마감이 다를 수 있으니 원문에서 신청할 세부사업을 확인하세요.
        </p>
      )}
      {children.length > 0 && (
        <>
          <div>제목에 이 통합 공고 이름을 적은 모집 중 세부사업 {children.length}건</div>
          <ul>
            {children.map((n) => (
              <li key={n.notice_id}>
                <NoticeLine n={n} />
              </li>
            ))}
          </ul>
        </>
      )}
      {program && total > 0 && (
        <>
          <p>
            K-Startup이 <b>{program}</b> 사업으로 묶은 공고입니다. 같은 사업의 다른 공고 {total}건 중 모집 중인 공고는 {open}건입니다.
          </p>
          {items.length > 0 && (
            <ul>
              {items.map((n) => (
                <li key={n.notice_id}>
                  <NoticeLine n={n} />
                </li>
              ))}
            </ul>
          )}
          {open > items.length && <div className="muted">마감이 가까운 {items.length}건만 보여 드립니다.</div>}
        </>
      )}
    </section>
  );
}
