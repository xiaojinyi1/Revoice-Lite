import test from "node:test";
import assert from "node:assert/strict";
import {
  PROVIDER_ROLES,
  baseUrlForProtocol,
  capabilitiesForModel,
  modelsForProtocol,
  resolveModelSelection,
  rolesForProvider,
} from "../src/provider-presets.js";

const zhipu = {
  default_protocol: "openai_chat",
  default_model: "glm-5.4",
  protocols: [
    { id: "openai_chat", base_url: "https://open.bigmodel.cn/api/paas/v4" },
    { id: "openai_responses", base_url: "https://open.bigmodel.cn/api/v1" },
  ],
  models: [
    {
      id: "glm-5.4",
      protocols: ["openai_chat", "openai_responses"],
      capabilities: { vision: true, audio: false },
    },
    {
      id: "glm-5.3-flash",
      protocols: ["openai_chat"],
      capabilities: { vision: true, audio: false },
    },
    {
      id: "glm-5.3",
      protocols: ["openai_chat"],
      capabilities: { vision: false, audio: false },
    },
  ],
};

test("models are filtered by protocol and fall back to a compatible model", () => {
  assert.deepEqual(modelsForProtocol(zhipu, "openai_responses").map((m) => m.id), ["glm-5.4"]);
  assert.deepEqual(modelsForProtocol(zhipu, "openai_chat").map((m) => m.id), ["glm-5.4", "glm-5.3-flash", "glm-5.3"]);
  assert.equal(baseUrlForProtocol(zhipu, "openai_responses"), "https://open.bigmodel.cn/api/v1");
  assert.equal(baseUrlForProtocol(zhipu, "custom_http"), "");
  assert.equal(resolveModelSelection(zhipu, "openai_chat", "glm-5.3-flash"), "glm-5.3-flash");
  assert.equal(resolveModelSelection(zhipu, "openai_responses", "glm-5.3-flash"), "glm-5.4");
  assert.equal(resolveModelSelection(zhipu, "openai_chat", "unknown"), "glm-5.4");
  assert.equal(resolveModelSelection(zhipu, "unknown", "glm-5.4"), "");
});

test("capabilities use model defaults, clone them, and keep a custom-model fallback", () => {
  const caps = capabilitiesForModel(zhipu, "glm-5.3-flash");
  assert.deepEqual(caps, { vision: true, audio: false });
  caps.audio = true;
  assert.equal(zhipu.models[1].capabilities.audio, false);

  const fallback = { vision: true, audio: true };
  assert.deepEqual(capabilitiesForModel(zhipu, "custom-model", fallback), fallback);
  assert.notEqual(capabilitiesForModel(zhipu, "custom-model", fallback), fallback);
  assert.deepEqual(capabilitiesForModel(zhipu, "custom-model"), { vision: false, audio: false });
});

test("role helper reports the roles held by a provider", () => {
  assert.deepEqual(PROVIDER_ROLES, ["translation", "quality", "match"]);
  const bindings = {
    translation: { provider_id: "p1", valid: true },
    quality: { provider_id: "p1", valid: true },
    match: null,
  };
  assert.deepEqual(rolesForProvider(bindings, "p1"), ["translation", "quality"]);
  assert.deepEqual(rolesForProvider(bindings, "p2"), []);
});
