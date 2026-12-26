import { t } from "../i18n.js";
import { esc } from "../utils.js";

export async function renderNotFoundPage(container) {
  container.innerHTML = `
    <section class="card stack">
      <h1>${esc(t("notFound.title"))}</h1>
      <p class="muted">${esc(t("notFound.body"))}</p>
      <div><a class="btn btn-primary" href="#/projects">${esc(t("notFound.home"))}</a></div>
    </section>`;
  return undefined;
}
