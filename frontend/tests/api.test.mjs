import test from "node:test";
import assert from "node:assert/strict";
import { API_BASE, ApiError, api, apiUrl, request } from "../src/api.js";

function jsonResponse(status, payload, statusText = "") {
  const body = payload === undefined ? "" : JSON.stringify(payload);
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText,
    headers: {
      get: (name) => (String(name).toLowerCase() === "content-type" ? "application/json" : null),
    },
    text: async () => body,
  };
}

function withFetch(mock, run) {
  const original = globalThis.fetch;
  globalThis.fetch = mock;
  return Promise.resolve()
    .then(run)
    .finally(() => {
      globalThis.fetch = original;
    });
}

test("apiUrl joins the API base and drops empty query values", () => {
  assert.equal(API_BASE, "/api");
  assert.equal(apiUrl("/projects"), "/api/projects");
  assert.equal(
    apiUrl("/tasks", { project_id: "p 1", limit: 10, empty: "", missing: null, no: undefined }),
    "/api/tasks?project_id=p+1&limit=10",
  );
  assert.equal(apiUrl("/tasks", {}), "/api/tasks");
});

test("request sends JSON bodies and parses JSON responses", async () => {
  let captured = null;
  await withFetch(
    async (url, init) => {
      captured = { url, init };
      return jsonResponse(200, { ok: true });
    },
    async () => {
      const data = await request("/projects", {
        method: "POST",
        body: { name: "demo" },
        query: { q: "a b" },
      });
      assert.deepEqual(data, { ok: true });
    },
  );
  assert.equal(captured.url, "/api/projects?q=a+b");
  assert.equal(captured.init.method, "POST");
  assert.equal(captured.init.headers["Content-Type"], "application/json");
  assert.equal(captured.init.body, '{"name":"demo"}');
});

test("request leaves multipart Content-Type to the browser", async () => {
  let captured = null;
  const form = new FormData();
  form.set("file", new Blob(["data"], { type: "text/plain" }), "demo.txt");
  await withFetch(
    async (url, init) => {
      captured = { url, init };
      return jsonResponse(201, { id: "m1" });
    },
    () => request("/voices", { method: "POST", form }),
  );
  assert.equal(captured.url, "/api/voices");
  assert.equal(captured.init.body, form);
  assert.equal(captured.init.headers["Content-Type"], undefined);
});

test("request maps backend error envelopes to ApiError", async () => {
  await withFetch(
    async () =>
      jsonResponse(
        409,
        { error: { code: "REVISION_CONFLICT", message: "stale revision", details: { expected: 2 } } },
        "Conflict",
      ),
    async () => {
      await assert.rejects(
        () => request("/projects/p/segments/s", { method: "PATCH", body: {} }),
        (error) => {
          assert.ok(error instanceof ApiError);
          assert.equal(error.code, "REVISION_CONFLICT");
          assert.equal(error.status, 409);
          assert.deepEqual(error.details, { expected: 2 });
          return true;
        },
      );
    },
  );
});

test("request wraps network failures as NETWORK errors", async () => {
  await withFetch(
    async () => {
      throw new Error("offline");
    },
    async () => {
      await assert.rejects(
        () => request("/health"),
        (error) => error instanceof ApiError && error.code === "NETWORK" && error.status === 0,
      );
    },
  );
});

test("api helpers build the documented URLs", () => {
  assert.equal(api.artifactDownloadUrl("p/1", "a 2"), "/api/projects/p%2F1/artifacts/a%202/download");
  assert.equal(
    api.segmentAudioUrl("p1", "s1", { generation_id: "g1" }),
    "/api/projects/p1/segments/s1/audio?generation_id=g1",
  );
  assert.equal(api.mediaSourceUrl("p1", "m1", true), "/api/projects/p1/media/m1/source?download=1");
  assert.equal(
    api.matchSegmentAudioUrl("p 1", "r/2", 3),
    "/api/projects/p%201/match-reports/r%2F2/segments/3/audio",
  );
  assert.equal(api.backupDownloadUrl("b a.zip"), "/api/backups/b%20a.zip/download");
  assert.equal(api.speechAudioUrl("sp 1"), "/api/speech/generations/sp%201/audio");
  assert.equal(apiUrl("/voices", { include_deleted: "true" }), "/api/voices?include_deleted=true");
});

test("api methods use the expected verbs, paths, and payloads", async () => {
  const calls = [];
  await withFetch(
    async (url, init) => {
      calls.push({ url, method: init.method, body: init.body });
      return jsonResponse(200, {});
    },
    async () => {
      await api.updateSegment("p1", "s1", { text: "hi", expected_revision: 3 });
      await api.exportSubtitles("p1", { format: "srt", content: "source" });
      await api.bindRole("translation", "prov1");
      await api.deleteBackup("b.zip", true);
      await api.listVoices(true);
      await api.runMaintenance("vacuum", true);
      await api.createMatchReport("p1", { source: "text", text: "hello" });
      await api.listMatchReports("p1", { media_id: "m1" });
      await api.getLatestMatchReport("p1", { media_id: "m1" });
      await api.getMatchReport("p1", "r1");
      await api.clearMatchEvidence("p1", "r1");
      await api.createSpeechGeneration({ voice_id: "v1", text: "hello" });
      await api.listSpeechGenerations(20);
      await api.listSpeechGenerations();
    },
  );
  assert.deepEqual(calls[0], {
    url: "/api/projects/p1/segments/s1",
    method: "PATCH",
    body: '{"text":"hi","expected_revision":3}',
  });
  assert.deepEqual(calls[1], {
    url: "/api/projects/p1/subtitles/export",
    method: "POST",
    body: '{"format":"srt","content":"source"}',
  });
  assert.equal(calls[2].url, "/api/providers/bindings/translation");
  assert.equal(calls[2].method, "PUT");
  assert.equal(calls[2].body, '{"provider_id":"prov1"}');
  assert.equal(calls[3].url, "/api/backups/b.zip?confirm=true");
  assert.equal(calls[3].method, "DELETE");
  assert.equal(calls[4].url, "/api/voices?include_deleted=true");
  assert.equal(calls[5].url, "/api/maintenance/vacuum");
  assert.equal(calls[5].body, '{"confirm":true}');
  assert.equal(calls[6].url, "/api/projects/p1/match-reports");
  assert.equal(calls[6].method, "POST");
  assert.equal(calls[6].body, '{"source":"text","text":"hello"}');
  assert.equal(calls[7].url, "/api/projects/p1/match-reports?media_id=m1");
  assert.equal(calls[8].url, "/api/projects/p1/match-reports/latest?media_id=m1");
  assert.equal(calls[9].url, "/api/projects/p1/match-reports/r1");
  assert.equal(calls[10].url, "/api/projects/p1/match-reports/r1/clear-evidence");
  assert.equal(calls[10].method, "POST");
  assert.deepEqual(calls[11], {
    url: "/api/speech/generations",
    method: "POST",
    body: '{"voice_id":"v1","text":"hello"}',
  });
  assert.deepEqual(calls[12], {
    url: "/api/speech/generations?limit=20",
    method: "GET",
    body: undefined,
  });
  assert.deepEqual(calls[13], {
    url: "/api/speech/generations?limit=50",
    method: "GET",
    body: undefined,
  });
});

test("provider preset and bulk role helpers use the expected endpoints", async () => {
  const calls = [];
  await withFetch(
    async (url, init) => {
      calls.push({ url, init });
      return jsonResponse(200, {});
    },
    async () => {
      await api.listProviderPresets();
      await api.setProviderRoles("p 1", ["translation", "match"]);
    },
  );
  assert.equal(calls[0].url, "/api/providers/presets");
  assert.equal(calls[1].url, "/api/providers/p%201/roles");
  assert.equal(calls[1].init.method, "PUT");
  assert.equal(calls[1].init.body, '{"roles":["translation","match"]}');
});
