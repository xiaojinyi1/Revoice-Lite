export const PROVIDER_ROLES = ["translation", "quality", "match"];

export function protocolIdsForPreset(preset) {
  return (preset?.protocols ?? []).map((protocol) => protocol.id);
}

export function modelsForProtocol(preset, protocolId) {
  return (preset?.models ?? []).filter((model) =>
    (model.protocols ?? []).includes(protocolId),
  );
}

export function baseUrlForProtocol(preset, protocolId) {
  const protocol = (preset?.protocols ?? []).find((item) => item.id === protocolId);
  return protocol?.base_url ?? "";
}

export function resolveModelSelection(preset, protocolId, currentModelId) {
  const models = modelsForProtocol(preset, protocolId);
  if (!models.length) return "";
  if (models.some((model) => model.id === currentModelId)) return currentModelId;
  if (models.some((model) => model.id === preset?.default_model)) return preset.default_model;
  return models[0].id;
}

export function capabilitiesForModel(preset, modelId, fallback = { vision: false, audio: false }) {
  const model = (preset?.models ?? []).find((item) => item.id === modelId);
  const source = model?.capabilities ?? fallback;
  return { vision: Boolean(source.vision), audio: Boolean(source.audio) };
}

export function rolesForProvider(bindings, providerId) {
  return PROVIDER_ROLES.filter(
    (role) => bindings?.[role]?.provider_id === providerId,
  );
}
