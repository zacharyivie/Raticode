import assert from "node:assert/strict";
import fs from "node:fs";
import { afterEach, beforeEach, describe, test } from "node:test";
import {
  CHAT_ATTACHMENT_MAX_COUNT,
  CHAT_ATTACHMENT_MAX_FILE_BYTES,
  CHAT_ATTACHMENT_MAX_TOTAL_BYTES,
  encodeChatAttachments,
  readChatAttachments,
  uploadChatAttachments,
} from "./chatAttachments.js";

// App.test.mjs covers reading small files, a good upload, request mapping and the clipboard
// helpers. These cover each refusal, the base64 chunk edges, the upload error and the limits
// the backend enforces. Stub files carry only a size, so no real 20 MB buffers are made.
const MB = 1024 * 1024;
const stub = (name, size) => ({ name, size, type: "text/plain" });

describe("readChatAttachments refusals", () => {
  test("a 6th file is refused and the first 5 are kept, counting attachments already in the message", () => {
    const already = readChatAttachments([stub("a.txt", 10), stub("b.txt", 10)]).attachments;
    const { attachments, error } = readChatAttachments(
      [stub("c.txt", 10), stub("d.txt", 10), stub("e.txt", 10), stub("f.txt", 10), stub("g.txt", 10)],
      already,
    );
    assert.deepEqual(attachments.map((item) => item.name), ["a.txt", "b.txt", "c.txt", "d.txt", "e.txt"]);
    assert.equal(error, "You can attach up to 5 files.");
  });

  test("a file over the per-file limit is refused by name and the files after it are kept", () => {
    const { attachments, error } = readChatAttachments([
      stub("small.txt", 100),
      stub("huge.bin", CHAT_ATTACHMENT_MAX_FILE_BYTES + 1),
      stub("after.txt", 200),
    ]);
    assert.deepEqual(attachments.map((item) => item.name), ["small.txt", "after.txt"]);
    assert.equal(error, "huge.bin is larger than 20 MB.");
  });

  test("a file at exactly the per-file limit is accepted", () => {
    const { attachments, error } = readChatAttachments([stub("edge.bin", CHAT_ATTACHMENT_MAX_FILE_BYTES)]);
    assert.equal(attachments.length, 1);
    assert.equal(error, "");
  });

  test("a file that would push the total past the message limit stops the loop", () => {
    const { attachments, error } = readChatAttachments([
      stub("one.bin", 15 * MB),
      stub("two.bin", 15 * MB),
      stub("three.bin", 15 * MB),
      stub("four.txt", 10),
    ]);
    assert.deepEqual(attachments.map((item) => item.name), ["one.bin", "two.bin"]);
    assert.equal(error, "Attachments cannot exceed 40 MB in one message.");
  });

  test("the total counts attachments already in the message", () => {
    const already = readChatAttachments([stub("one.bin", 20 * MB), stub("two.bin", 20 * MB)]).attachments;
    const { attachments, error } = readChatAttachments([stub("tiny.txt", 1)], already);
    assert.deepEqual(attachments.map((item) => item.name), ["one.bin", "two.bin"]);
    assert.equal(error, "Attachments cannot exceed 40 MB in one message.");
  });

  test("a repeated error appears once, and different errors are joined", () => {
    const repeated = readChatAttachments([
      stub("big.bin", CHAT_ATTACHMENT_MAX_FILE_BYTES + 1),
      stub("big.bin", CHAT_ATTACHMENT_MAX_FILE_BYTES + 1),
    ]);
    assert.equal(repeated.attachments.length, 0);
    assert.equal(repeated.error, "big.bin is larger than 20 MB.");

    const mixed = readChatAttachments([
      stub("big.bin", CHAT_ATTACHMENT_MAX_FILE_BYTES + 1),
      stub("a.txt", 1), stub("b.txt", 1), stub("c.txt", 1), stub("d.txt", 1), stub("e.txt", 1),
      stub("f.txt", 1),
    ]);
    assert.equal(mixed.attachments.length, 5);
    assert.equal(mixed.error, "big.bin is larger than 20 MB. You can attach up to 5 files.");
  });
});

describe("uploadChatAttachments errors", () => {
  let previousWindow;
  beforeEach(() => {
    previousWindow = globalThis.window;
    globalThis.window = { goferApiBaseUrl: "http://127.0.0.1:8765/api" };
  });
  afterEach(() => {
    if (previousWindow === undefined) delete globalThis.window;
    else globalThis.window = previousWindow;
  });

  const pending = () => [{
    file: { name: "a.txt", size: 2, text: async () => "hi" },
    name: "a.txt",
    size: 2,
    type: "text/plain",
  }];
  const reply = (status, body) => async () => ({ ok: false, status, json: async () => body });

  test("a refused upload throws the server's error text", async () => {
    await assert.rejects(
      uploadChatAttachments(pending(), "thread-1", reply(413, { error: "Attachments cannot exceed 40 MB in one message." })),
      { message: "Attachments cannot exceed 40 MB in one message." },
    );
  });

  test("a refused upload with no error text names the status", async () => {
    await assert.rejects(
      uploadChatAttachments(pending(), "thread-1", reply(500, {})),
      { message: "Attachment upload returned 500" },
    );
  });
});

describe("encodeChatAttachments base64", () => {
  for (const length of [0x8000 - 1, 0x8000, 0x8000 + 1, 2 * 0x8000 + 17]) {
    test(`${length} bytes encode the same as Buffer`, async () => {
      const bytes = new Uint8Array(length);
      for (let index = 0; index < length; index += 1) bytes[index] = (index * 31 + 7) & 0xff;
      const file = { arrayBuffer: async () => bytes.buffer };
      const [encoded] = await encodeChatAttachments([{ file, name: "blob.bin", type: "application/octet-stream" }]);
      assert.equal(encoded.data, Buffer.from(bytes).toString("base64"));
      assert.equal(encoded.name, "blob.bin");
    });
  }
});

test("the attachment limits match the backend's chat_media.py", () => {
  const source = fs.readFileSync(new URL("../../../src/gofer/ui/chat_media.py", import.meta.url), "utf8");
  const pythonConstant = (name) => {
    const match = source.match(new RegExp(`^${name}\\s*=\\s*([\\d\\s*]+)$`, "m"));
    assert.ok(match, `${name} is not a plain integer product in chat_media.py`);
    return match[1].split("*").reduce((product, factor) => product * Number(factor.trim()), 1);
  };
  assert.equal(CHAT_ATTACHMENT_MAX_COUNT, pythonConstant("CHAT_ATTACHMENT_MAX_COUNT"));
  assert.equal(CHAT_ATTACHMENT_MAX_FILE_BYTES, pythonConstant("CHAT_ATTACHMENT_MAX_FILE_BYTES"));
  assert.equal(CHAT_ATTACHMENT_MAX_TOTAL_BYTES, pythonConstant("CHAT_ATTACHMENT_MAX_TOTAL_BYTES"));
});
