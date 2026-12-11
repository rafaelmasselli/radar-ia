const PREFIX = "[radar-ia]";

function describe(cause: unknown): string {
  return cause instanceof Error ? cause.message : String(cause);
}

function withCause(cause: unknown): string[] {
  return cause === undefined ? [] : [describe(cause)];
}

export interface Logger {
  info(message: string): void;
  warn(message: string, cause?: unknown): void;
  error(message: string, cause?: unknown): void;
}

/** Minimal prefixed logger, so the app's messages are easy to find in the journal. */
export const logger: Logger = {
  info: (message: string): void => {
    console.info(PREFIX, message);
  },
  warn: (message: string, cause?: unknown): void => {
    console.warn(PREFIX, message, ...withCause(cause));
  },
  error: (message: string, cause?: unknown): void => {
    console.error(PREFIX, message, ...withCause(cause));
  },
};
