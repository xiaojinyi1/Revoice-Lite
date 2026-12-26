import test from "node:test";
import assert from "node:assert/strict";
import {
  INVALID_BINDING_VALUE,
  NO_AI_VALUE,
  TRANSLATION_PROTOCOLS,
  applyBindingSelection,
  bindingOptionsHtml,
  bindingSelectorState,
  eligibleProviders,
  isBindingValid,
  providerOptionLabel,
} from "../src/binding-selector.js";

function provider(id, extra = {}) {
  return {
    id,
    name: `${id} Provider`,
    protocol: "openai_chat",
    model: `${id}-model`,
    capabilities: { vision: false, audio: false },
    ...extra,
  };
}

test("eligibleProviders filters deleted providers and enforces translation protocols", () => {
  const providers = [
    provider("chat"),
    provider("responses", { protocol: "openai_responses" }),
    provider("custom", { protocol: "custom_http" }),
    provider("deleted-flag", { deleted: true }),
    provider("deleted-at", { deleted_at: "2026-12-16T00:00:00Z" }),
    provider("no-id", { id: "" }),
  ];
  assert.deepEqual(
    eligibleProviders("translation", providers).map((item) => item.id),
    ["chat", "responses"],
  );
  assert.deepEqual(
    eligibleProviders("quality", providers).map((item) => item.id),
    ["chat", "responses", "custom"],
  );
  assert.deepEqual(eligibleProviders("match", []), []);
  assert.deepEqual(TRANSLATION_PROTOCOLS, ["openai_responses", "openai_chat"]);
  assert.equal(NO_AI_VALUE, "__no_ai__");
  assert.equal(INVALID_BINDING_VALUE, "__invalid_binding__");
});

test("bindingSelectorState keeps a valid binding that is missing from the provider list", () => {
  const active = [provider("chat")];
  const valid = {
    valid: true,
    provider: provider("elsewhere", { protocol: "openai_responses" }),
  };
  const translation = bindingSelectorState("translation", active, valid);
  assert.deepEqual(
    translation.options.map((option) => option.value),
    ["elsewhere", "chat"],
  );
  assert.equal(translation.selectedValue, "elsewhere");
  assert.equal(translation.options[0].selected, true);
  assert.equal(translation.options[0].disabled, false);
  assert.equal(translation.bindingValid, true);
  assert.equal(translation.disabled, false);

  const empty = bindingSelectorState("translation", [], null);
  assert.equal(empty.options.length, 1);
  assert.equal(empty.options[0].kind, "placeholder");
  assert.equal(empty.options[0].selected, true);
  assert.equal(empty.options[0].disabled, true);
  assert.equal(empty.disabled, true);
  assert.equal(empty.selectedValue, "");
});

test("translation options use a placeholder and never offer no-AI", () => {
  const active = [
    provider("chat"),
    provider("responses", { protocol: "openai_responses" }),
  ];
  const state = bindingSelectorState("translation", active, null);
  assert.deepEqual(
    state.options.map((option) => [
      option.value,
      option.kind,
      option.selected,
      option.disabled,
    ]),
    [
      ["", "placeholder", true, true],
      ["chat", "provider", false, false],
      ["responses", "provider", false, false],
    ],
  );
  assert.equal(state.selectedValue, "");
  assert.equal(state.unbound, true);
  assert.equal(state.bindingValid, false);
});

test("invalid bindings are selected disabled options", () => {
  const active = [provider("chat")];
  const quality = bindingSelectorState("quality", active, {
    valid: false,
    provider_id: "removed-id",
  });
  assert.deepEqual(
    quality.options.map((option) => [option.kind, option.selected, option.disabled]),
    [
      ["invalid", true, true],
      ["none", false, false],
      ["provider", false, false],
    ],
  );
  assert.equal(quality.selectedValue, INVALID_BINDING_VALUE);
  assert.equal(quality.bindingValid, false);
  assert.equal(quality.invalid, true);
  assert.equal(quality.unbound, false);

  const translation = bindingSelectorState("translation", active, {
    valid: false,
    provider_id: "removed-id",
  });
  assert.deepEqual(
    translation.options.map((option) => option.kind),
    ["invalid", "provider"],
  );
  assert.equal(translation.options[0].disabled, true);
  assert.equal(translation.selectedValue, INVALID_BINDING_VALUE);
});

test("quality and match default unbound selection to no-AI", () => {
  for (const role of ["quality", "match"]) {
    const state = bindingSelectorState(
      role,
      [provider("custom", { protocol: "custom_http" })],
      null,
    );
    assert.equal(state.selectedValue, NO_AI_VALUE);
    assert.deepEqual(
      state.options.map((option) => [option.kind, option.selected]),
      [
        ["none", true],
        ["provider", false],
      ],
    );
  }
});

test("providerOptionLabel and isBindingValid handle missing text", () => {
  assert.equal(providerOptionLabel({ id: "p1", name: "P1", model: "m1" }), "P1 · m1");
  assert.equal(providerOptionLabel({ id: "p1", name: "P1", model: "" }), "P1");
  assert.equal(providerOptionLabel({ id: "p1", name: "", model: "m1" }), "p1 · m1");
  assert.equal(isBindingValid({ valid: true, provider: provider("p1") }), true);
  assert.equal(
    isBindingValid({ valid: true, provider: provider("p1", { deleted: true }) }),
    false,
  );
  assert.equal(isBindingValid(null), false);
});

test("bindingOptionsHtml renders labels, selection and disabled state", () => {
  const state = {
    options: [
      {
        value: INVALID_BINDING_VALUE,
        kind: "invalid",
        label: "ignored",
        selected: true,
        disabled: true,
      },
      { value: NO_AI_VALUE, kind: "none", selected: false, disabled: false },
      {
        value: "p1",
        kind: "provider",
        provider: { id: "p1", name: "P1 <x>", model: "m1" },
        selected: false,
        disabled: false,
      },
      {
        value: "p2",
        kind: "provider",
        provider: { id: "p2", name: "P2", model: "" },
        selected: true,
        disabled: false,
      },
    ],
    selectedValue: "p2",
  };
  const html = bindingOptionsHtml(state, {
    placeholder: "Select",
    noAi: "Do not use AI",
    invalid: "Invalid",
  });
  assert.match(html, /<option value="__invalid_binding__" selected disabled>Invalid<\/option>/);
  assert.match(html, /<option value="__no_ai__">Do not use AI<\/option>/);
  assert.match(html, /<option value="p1">P1 &lt;x&gt; · m1<\/option>/);
  assert.match(html, /<option value="p2" selected>P2<\/option>/);
  assert.doesNotMatch(html, /ignored/);
});

test("applyBindingSelection only calls the API for real changes", async () => {
  const calls = [];
  const api = {
    async bindRole(role, providerId) {
      calls.push(["bind", role, providerId]);
      return {
        quality: {
          role: "quality",
          provider_id: providerId,
          valid: true,
          provider: { id: providerId },
        },
      };
    },
    async unbindRole(role) {
      calls.push(["unbind", role]);
      return { quality: null };
    },
  };
  const bound = { valid: true, provider_id: "p1", provider: { id: "p1" } };
  assert.equal(await applyBindingSelection(api, "quality", INVALID_BINDING_VALUE, bound), null);
  assert.equal(await applyBindingSelection(api, "quality", "", bound), null);
  assert.equal(await applyBindingSelection(api, "quality", NO_AI_VALUE, null), null);
  assert.equal(await applyBindingSelection(api, "quality", "p1", bound), null);
  assert.deepEqual(await applyBindingSelection(api, "quality", "p2", bound), {
    quality: {
      role: "quality",
      provider_id: "p2",
      valid: true,
      provider: { id: "p2" },
    },
  });
  assert.deepEqual(await applyBindingSelection(api, "quality", NO_AI_VALUE, bound), {
    quality: null,
  });
  assert.deepEqual(calls, [
    ["bind", "quality", "p2"],
    ["unbind", "quality"],
  ]);
});
