import test from "node:test";
import assert from "node:assert/strict";
import {
  isSameRoute,
  pageTitleKey,
  parseHash,
  parseQuery,
  projectHash,
  replaceQuery,
} from "../src/core.js";

test("parseQuery reads URL query strings", () => {
  assert.deepEqual(parseQuery("tab=dub&version=v1"), { tab: "dub", version: "v1" });
  assert.deepEqual(parseQuery(""), {});
});

test("parseHash resolves every top-level route and project detail", () => {
  assert.deepEqual(parseHash(""), { name: "projects", query: {} });
  assert.equal(parseHash("#/projects").name, "projects");
  assert.equal(parseHash("#/voices?include=1").name, "voices");
  assert.equal(parseHash("#/providers").name, "providers");
  assert.equal(parseHash("#/tasks").name, "tasks");
  assert.equal(parseHash("#/settings").name, "settings");
  assert.equal(parseHash("#/data").name, "data");
  assert.equal(parseHash("#/nope").name, "notFound");
});

test("parseHash decodes project ids and keeps the full query", () => {
  const route = parseHash("#/projects/proj%20one?tab=dub&version=v1");
  assert.equal(route.name, "project");
  assert.equal(route.projectId, "proj one");
  assert.equal(route.query.tab, "dub");
  assert.equal(route.query.version, "v1");
});

test("projectHash encodes ids, filters empty extras, and builds query strings", () => {
  assert.equal(projectHash("p 1"), "#/projects/p%201");
  assert.equal(projectHash("p1", "quality"), "#/projects/p1?tab=quality");
  assert.equal(
    projectHash("p1", "transcript", { version: "v 2", empty: "", nope: null, zero: 0 }),
    "#/projects/p1?tab=transcript&version=v+2&zero=0",
  );
});

test("replaceQuery merges, removes empty values, and keeps route kind", () => {
  assert.equal(
    replaceQuery({ name: "project", projectId: "p1", query: { tab: "media", version: "v1" } }, { version: "" }),
    "#/projects/p1?tab=media",
  );
  assert.equal(
    replaceQuery({ name: "tasks", query: { limit: "10" } }, { project_id: "p1" }),
    "#/tasks?limit=10&project_id=p1",
  );
  assert.equal(replaceQuery({ name: "settings", query: {} }, { a: "b" }), "#/settings?a=b");
});

test("route helpers compare and title routes", () => {
  assert.equal(isSameRoute(parseHash("#/projects/p1"), parseHash("#/projects/p1?tab=dub")), true);
  assert.equal(isSameRoute(parseHash("#/projects/p1"), parseHash("#/projects/p2")), false);
  assert.equal(isSameRoute(parseHash("#/voices"), parseHash("#/projects")), false);
  assert.equal(pageTitleKey({ name: "voices" }), "nav.voices");
  assert.equal(pageTitleKey({ name: "project" }), "nav.projects");
  assert.equal(pageTitleKey({ name: "mystery" }), "app.title");
});

test("parseHash resolves the speech route and its title", () => {
  assert.deepEqual(parseHash("#/speech?x=1"), { name: "speech", query: { x: "1" } });
  assert.deepEqual(parseHash("#/speech"), { name: "speech", query: {} });
  assert.equal(pageTitleKey({ name: "speech" }), "nav.speech");
});
