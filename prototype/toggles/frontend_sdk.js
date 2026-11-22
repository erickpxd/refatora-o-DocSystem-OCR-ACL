/**
 * Paperless-ngx Modernized SPA — Feature Toggle Client (FlagSmith + Env Fallback)
 * Atividade #2 — Feature Toggles & Armadilhas de Migração (Jala University)
 */

export class PaperlessFeatureToggleUI {
  constructor({ flagsmithUrl = "/api/v1/flags", fallbackFlags = {} } = {}) {
    this.flagsmithUrl = flagsmithUrl;
    this.flags = {
      ff_ocr_microservice: true,
      ff_ocr_auto_fallback: true,
      ff_search_microservice: true,
      ff_view_microservice: true,
      ff_search_dual_write: true,
      ...fallbackFlags,
    };
  }

  async syncWithFlagSmith(environmentKey) {
    if (!environmentKey) {
      return { source: "env-fallback", flags: this.flags };
    }
    try {
      const response = await fetch(this.flagsmithUrl, {
        headers: {
          "X-Environment-Key": environmentKey,
          Accept: "application/json",
        },
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const payload = await response.json();
      for (const item of payload) {
        const key = item?.feature?.name || item?.name;
        if (key && key in this.flags) {
          this.flags[key] = Boolean(item.enabled);
        }
      }
      return { source: "flagsmith", flags: this.flags };
    } catch (_err) {
      // Fallback seguro para estado local/env sem quebrar a experiência do usuário
      return { source: "env-fallback", flags: this.flags };
    }
  }

  resolveEndpoints(documentId = ":id") {
    return {
      ocr: this.flags.ff_ocr_microservice
        ? "/api/v1/ocr/process"
        : "/api/documents/post_document/",
      search: this.flags.ff_search_microservice
        ? "/api/v1/search/query"
        : "/api/documents/",
      view: this.flags.ff_view_microservice
        ? `/api/v1/view/documents/${documentId}`
        : `/api/documents/${documentId}/preview/`,
    };
  }
}
