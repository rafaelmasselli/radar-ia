export interface CliOptions {
  /** Start in the tray without showing the window (used by autostart). */
  readonly hidden: boolean;
  /** PNG output path for the self-test; null outside self-test mode. */
  readonly selftestOutput: string | null;
}

const SELFTEST_FLAG = "--selftest=";

/** Reads the app options from the command-line arguments. */
export function parseCli(argv: readonly string[]): CliOptions {
  const selftest = argv.find((arg) => arg.startsWith(SELFTEST_FLAG));
  const output = selftest?.slice(SELFTEST_FLAG.length);
  return {
    hidden: argv.includes("--hidden"),
    selftestOutput: output === undefined || output === "" ? null : output,
  };
}
