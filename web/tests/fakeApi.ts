// 장애 시험용 가짜 API(node http). 경로마다 처리기를 바꿔 끼운다. 운영·실제 API에는 접속하지 않는다.
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";

export type Handler = (req: IncomingMessage, res: ServerResponse) => void;

export async function fakeApi(handler: Handler): Promise<{ url: string; hits: string[]; close: () => Promise<void> }> {
  const hits: string[] = [];
  const srv = createServer((req, res) => {
    hits.push(`${req.method} ${req.url}`);
    req.resume();
    handler(req, res);
  });
  await new Promise<void>((ok) => srv.listen(0, "127.0.0.1", ok));
  return {
    url: `http://127.0.0.1:${(srv.address() as AddressInfo).port}`,
    hits,
    close: () =>
      new Promise((ok) => {
        srv.closeAllConnections();
        srv.close(() => ok());
      }),
  };
}

export const json = (res: ServerResponse, status: number, body: unknown) => {
  res.writeHead(status, { "content-type": "application/json" });
  res.end(JSON.stringify(body));
};
/** 아무도 듣지 않는 주소(연결 거부) */
export async function closedUrl(): Promise<string> {
  const a = await fakeApi(() => undefined);
  await a.close();
  return a.url;
}
/** 응답하지 않는다(API가 멈춘 상황) */
export const hang: Handler = () => undefined;
