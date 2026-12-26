import { esc } from "./utils.js";

export const TRANSLATION_PROTOCOLS = ["openai_responses", "openai_chat"];
export const NO_AI_VALUE = "__no_ai__";
export const INVALID_BINDING_VALUE = "__invalid_binding__";

function text(value) {
  return value == null ? "" : String(value);
}

function currentBindingId(binding) {
  return text(binding?.provider_id || binding?.provider?.id || "");
}

function isActiveProvider(provider) {
  return Boolean(
    provider &&
      typeof provider === "object" &&
      !Array.isArray(provider) &&
      text(provider.id).trim() &&
      !provider.deleted &&
      !provider.deleted_at,
  );
}

export function isBindingValid(binding) {
  return Boolean(
    binding &&
      binding.valid === true &&
      binding.provider &&
      typeof binding.provider === "object" &&
      !Array.isArray(binding.provider) &&
      !binding.provider.deleted,
  );
}

export function eligibleProviders(role, providers) {
  if (!Array.isArray(providers)) return [];
  return providers.filter((provider) => {
    if (!isActiveProvider(provider)) return false;
    if (role === "translation") return TRANSLATION_PROTOCOLS.includes(provider.protocol);
    return true;
  });
}

export function providerOptionLabel(provider) {
  const name = text(provider?.name || provider?.id || "");
  const model = text(provider?.model || "");
  return model ? `${name} · ${model}` : name;
}

export function bindingSelectorState(role, providers, binding) {
  const bindingValid = isBindingValid(binding);
  const hasBinding = binding != null;
  const invalid = hasBinding && !bindingValid;
  const currentId = currentBindingId(binding);
  const eligible = eligibleProviders(role, providers);

  const providerOptions = eligible.map((provider) => ({
    value: text(provider.id),
    kind: "provider",
    provider,
    label: providerOptionLabel(provider),
    selected: Boolean(bindingValid && text(provider.id) === currentId),
    disabled: false,
  }));

  if (bindingValid && !providerOptions.some((option) => option.value === currentId)) {
    providerOptions.unshift({
      value: currentId,
      kind: "provider",
      provider: binding.provider,
      label: providerOptionLabel(binding.provider),
      selected: true,
      disabled: false,
    });
  }

  let options;
  if (role === "translation") {
    options = [];
    if (invalid) {
      options.push({ value: INVALID_BINDING_VALUE, kind: "invalid", selected: true, disabled: true });
    } else if (!hasBinding) {
      options.push({ value: "", kind: "placeholder", selected: true, disabled: true });
    }
    options.push(...providerOptions);
  } else {
    options = [];
    if (invalid) {
      options.push({ value: INVALID_BINDING_VALUE, kind: "invalid", selected: true, disabled: true });
    }
    options.push({
      value: NO_AI_VALUE,
      kind: "none",
      selected: !hasBinding,
      disabled: false,
    });
    options.push(...providerOptions);
  }

  return {
    role,
    binding,
    bindingValid,
    invalid,
    unbound: !hasBinding,
    eligible,
    options,
    selectedValue: invalid ? INVALID_BINDING_VALUE : bindingValid ? currentId : role === "translation" ? "" : NO_AI_VALUE,
    disabled: role === "translation" ? options.every((option) => option.disabled) : false,
  };
}

export function bindingOptionsHtml(state, labels = {}) {
  const options = Array.isArray(state?.options) ? state.options : [];
  const dictionary = labels && typeof labels === "object" ? labels : {};
  return options
    .map((option) => {
      const kind = option?.kind;
      let label;
      if (kind === "placeholder") label = dictionary.placeholder;
      else if (kind === "none") label = dictionary.noAi;
      else if (kind === "invalid") label = dictionary.invalid;
      else if (kind === "provider") label = option.label ?? providerOptionLabel(option.provider);
      else label = option?.label;
      return `<option value="${esc(text(option?.value))}"${option?.selected ? " selected" : ""}${option?.disabled ? " disabled" : ""}>${esc(text(label))}</option>`;
    })
    .join("");
}

export async function applyBindingSelection(api, role, value, currentBinding) {
  if (value == null || value === "" || value === INVALID_BINDING_VALUE) return null;

  if (value === NO_AI_VALUE) {
    if (!currentBinding) return null;
    return api.unbindRole(role);
  }

  if (text(value) === currentBindingId(currentBinding)) return null;
  return api.bindRole(role, value);
}
