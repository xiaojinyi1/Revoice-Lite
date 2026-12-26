import test from "node:test";
import assert from "node:assert/strict";
import {
  clamp,
  esc,
  formatBytes,
  formatDate,
  formatDuration,
  formatPercent,
  formatSeconds,
  formatTime,
  parseJsonObject,
  shortId,
  toNumber,
  truthy,
  uniqueBy,
} from "../src/utils.js";

test("esc escapes HTML metacharacters", () => {
  assert.equal(esc(`<a href="x">'&`), "&lt;a href=&quot;x&quot;&gt;&#39;&amp;");
  assert.equal(esc(null), "");
  assert.equal(esc(undefined), "");
});

test("formatTime handles milliseconds, minutes, and hours", () => {
  assert.equal(formatTime(0), "00:00.000");
  assert.equal(formatTime(65000), "01:05.000");
  assert.equal(formatTime(3723456), "01:02:03.456");
  assert.equal(formatTime(-5), "00:00.000");
});

test("duration and byte formatting are human readable", () => {
  assert.equal(formatDuration(5000), "5.00s");
  assert.equal(formatDuration(12500), "12.5s");
  assert.equal(formatDuration(65000), "1m 05s");
  assert.equal(formatSeconds(1500), "1.50");
  assert.equal(formatBytes(0), "0 B");
  assert.equal(formatBytes(1536), "1.50 KB");
  assert.equal(formatBytes(15 * 1024 * 1024), "15.0 MB");
});

test("formatDate returns a dash for empty input and a year for valid input", () => {
  assert.equal(formatDate(null), "—");
  assert.equal(formatDate("nonsense"), "nonsense");
  assert.match(formatDate("2024-01-02T03:04:05Z", "en"), /2024/);
});

test("formatPercent handles ratios and already-scaled numbers", () => {
  assert.equal(formatPercent(0), "0%");
  assert.equal(formatPercent(0.5), "50%");
  assert.equal(formatPercent(1), "100%");
  assert.equal(formatPercent(37), "37%");
  assert.equal(formatPercent(0.125), "13%");
});

test("numeric helpers coerce and clamp", () => {
  assert.equal(clamp(5, 0, 3), 3);
  assert.equal(clamp(-2, 0, 3), 0);
  assert.equal(clamp("bad", 2, 5), 2);
  assert.equal(toNumber("12.5", 0), 12.5);
  assert.equal(toNumber("bad", 7), 7);
  assert.equal(truthy(true), true);
  assert.equal(truthy("true"), true);
  assert.equal(truthy(1), true);
  assert.equal(truthy("yes"), false);
});

test("shortId, uniqueBy, and parseJsonObject behave predictably", () => {
  assert.equal(shortId("1234567890"), "12345678…");
  assert.equal(shortId("abc", 8), "abc");
  assert.equal(shortId(null), "");
  const items = [
    { id: "a", value: 1 },
    { id: "b", value: 2 },
    { id: "a", value: 3 },
  ];
  assert.deepEqual(
    uniqueBy(items, (item) => item.id).map((item) => item.value),
    [1, 2],
  );
  assert.deepEqual(parseJsonObject('{"x":1}'), { x: 1 });
  assert.equal(parseJsonObject("[1,2]"), null);
  assert.deepEqual(parseJsonObject("", { fallback: true }), { fallback: true });
  assert.equal(parseJsonObject("{bad"), null);
});
