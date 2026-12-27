import { inflateRawSync } from "node:zlib";

/** HWPX(ZIP) 안의 XML 글을 모아 돌려준다. 받은 파일에 입력한 값이 들어갔는지 볼 때 쓴다 */
export function zipText(zip: Buffer): string {
  const out: string[] = [];
  const end = zip.lastIndexOf(Buffer.from([0x50, 0x4b, 5, 6]));
  let at = zip.readUInt32LE(end + 16);
  for (let i = 0; i < zip.readUInt16LE(end + 10); i++) {
    const [method, size, name, extra, comment, local] = [zip.readUInt16LE(at + 10), zip.readUInt32LE(at + 20), zip.readUInt16LE(at + 28), zip.readUInt16LE(at + 30), zip.readUInt16LE(at + 32), zip.readUInt32LE(at + 42)];
    if (zip.toString("utf-8", at + 46, at + 46 + name).endsWith(".xml")) {
      const start = local + 30 + zip.readUInt16LE(local + 26) + zip.readUInt16LE(local + 28);
      const data = zip.subarray(start, start + size);
      out.push((method === 8 ? inflateRawSync(data) : data).toString("utf-8"));
    }
    at += 46 + name + extra + comment;
  }
  return out.join("\n");
}
