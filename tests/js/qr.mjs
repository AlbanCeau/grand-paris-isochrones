// The saved picture's QR code (templates/map/94-qr.js) in Node, for tests/test_qr.py: the texts of argv[2], one JSON line of rows each.
import { readFileSync } from "node:fs";
import vm from "node:vm";

const ctx = vm.createContext({ TextEncoder });
vm.runInContext(readFileSync(new URL("../../src/idf_transit/templates/map/94-qr.js", import.meta.url), "utf8") + "globalThis.qrCode = qrCode;", ctx);
for (const text of JSON.parse(process.argv[2])) console.log(JSON.stringify(ctx.qrCode(text)?.map(r => r.map(Number).join("")) ?? null));
