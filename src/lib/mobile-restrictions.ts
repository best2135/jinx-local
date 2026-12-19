/**
 * Optional mobile-only model restrictions. See MOBILE_APP_SPEC.md /
 * jinx-mobile for the client — nothing here touches the web app, since web
 * never sends X-Device-Token. Keep this empty when every model should be
 * available on paired phones.
 */
export const MOBILE_HIDDEN_MODEL_KEYS = new Set<string>();
