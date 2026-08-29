import { JinxClientError } from "./errors";
import type {
  JinxCredentialInput,
  JinxCredentialKind,
  JinxCredentialMetadata,
  JinxCredentialReference,
} from "./types";

/**
 * The desktop bridge is intentionally the only caller that can supply a
 * secret.  The result of each operation is either an opaque reference or
 * metadata; credential values never cross this client boundary in a result.
 */
export type CredentialInvoker = (command: string, args?: Record<string, unknown>) => Promise<unknown>;

export interface CredentialPort {
  readonly available: boolean;
  listMetadata(): Promise<JinxCredentialMetadata[]>;
  store(input: JinxCredentialInput): Promise<JinxCredentialReference>;
  delete(reference: JinxCredentialReference): Promise<void>;
}

const CREDENTIAL_KINDS: readonly JinxCredentialKind[] = ["huggingFace", "mcp"];
const CREDENTIAL_ID = /^[A-Za-z0-9._-]{1,128}$/;

function invalidCredential(message: string): never {
  throw new JinxClientError(message, null);
}

function validateReference(reference: unknown): JinxCredentialReference {
  if (!reference || typeof reference !== "object" || Array.isArray(reference)) {
    return invalidCredential("credential store returned an invalid reference");
  }
  const candidate = reference as Record<string, unknown>;
  if (
    !CREDENTIAL_KINDS.includes(candidate.kind as JinxCredentialKind) ||
    typeof candidate.id !== "string" ||
    !CREDENTIAL_ID.test(candidate.id)
  ) {
    return invalidCredential("credential store returned an invalid reference");
  }
  return { kind: candidate.kind as JinxCredentialKind, id: candidate.id };
}

function validateMetadata(value: unknown): JinxCredentialMetadata[] {
  if (!Array.isArray(value)) return invalidCredential("credential store returned invalid metadata");
  return value.flatMap((item) => {
    if (!item || typeof item !== "object" || Array.isArray(item)) return [];
    const candidate = item as Record<string, unknown>;
    let reference: JinxCredentialReference;
    try {
      reference = validateReference(candidate.reference);
    } catch {
      return [];
    }
    const updatedAtUnixMs =
      candidate.updatedAtUnixMs === null
        ? null
        : typeof candidate.updatedAtUnixMs === "number" && Number.isFinite(candidate.updatedAtUnixMs)
          ? candidate.updatedAtUnixMs
          : null;
    return [{ reference, updatedAtUnixMs }];
  });
}

function validateInput(input: unknown): JinxCredentialInput {
  if (!input || typeof input !== "object" || Array.isArray(input)) {
    return invalidCredential("credential input is invalid");
  }
  const candidate = input as Record<string, unknown>;
  if (
    !CREDENTIAL_KINDS.includes(candidate.kind as JinxCredentialKind) ||
    typeof candidate.id !== "string" ||
    !CREDENTIAL_ID.test(candidate.id)
  ) {
    return invalidCredential("credential reference is invalid");
  }
  if (typeof candidate.secret !== "string" || !candidate.secret.trim() || candidate.secret.length > 2560) {
    return invalidCredential("credential secret is invalid");
  }
  return {
    kind: candidate.kind as JinxCredentialKind,
    id: candidate.id,
    secret: candidate.secret,
  };
}

/**
 * Create the narrow Tauri credential adapter.  Native errors are deliberately
 * replaced with action-level messages so OS details, targets, and accidental
 * secret echoes cannot reach the Settings UI.
 */
export function createTauriCredentialPort(invoke: CredentialInvoker): CredentialPort {
  return {
    available: true,
    async listMetadata() {
      try {
        return validateMetadata(await invoke("credential_list_metadata"));
      } catch {
        throw new JinxClientError("couldn't read saved credentials", null);
      }
    },
    async store(input) {
      const safeInput = validateInput(input);
      try {
        return validateReference(
          await invoke("credential_store", {
            request: {
              kind: safeInput.kind,
              id: safeInput.id,
              secret: safeInput.secret,
            },
          }),
        );
      } catch {
        throw new JinxClientError("couldn't save credential", null);
      }
    },
    async delete(reference) {
      const safeReference = validateReference(reference);
      try {
        await invoke("credential_delete", { reference: safeReference });
      } catch {
        throw new JinxClientError("couldn't remove credential", null);
      }
    },
  };
}

export function createUnavailableCredentialPort(message = "secure credential storage is unavailable"): CredentialPort {
  const unavailable = <T,>(): Promise<T> => Promise.reject<T>(new JinxClientError(message, 501));
  return {
    available: false,
    listMetadata: () => unavailable<JinxCredentialMetadata[]>(),
    store: () => unavailable<JinxCredentialReference>(),
    delete: () => unavailable<void>(),
  };
}
