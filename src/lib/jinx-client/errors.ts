export class JinxClientError extends Error {
  readonly name = "JinxClientError";

  constructor(
    message: string,
    readonly status: number | null,
  ) {
    super(message);
  }
}
