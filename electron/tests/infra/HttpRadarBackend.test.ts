import assert from "node:assert/strict";
import { describe, it } from "node:test";

import type { ServiceManager } from "../../src/core/ports.js";
import {
  HttpRadarBackend,
  type HttpRadarBackendOptions,
} from "../../src/infra/HttpRadarBackend.js";

interface Call {
  readonly url: string;
  readonly init: RequestInit | undefined;
}

/** Fake fetch that answers from a queue of statuses (null = network error). */
function fakeFetch(statuses: (number | null)[]): { fetch: typeof fetch; calls: Call[] } {
  const calls: Call[] = [];
  const fetchStub = (input: string | URL | Request, init?: RequestInit): Promise<Response> => {
    calls.push({ url: input instanceof Request ? input.url : input.toString(), init });
    const status = statuses.length > 0 ? statuses.shift() : 200;
    return status === null || status === undefined
      ? Promise.reject(new TypeError("fetch failed"))
      : Promise.resolve(new Response(null, { status }));
  };
  return { fetch: fetchStub, calls };
}

function fakeServices(): ServiceManager & { started: string[] } {
  const started: string[] = [];
  return {
    started,
    start: (unit) => {
      started.push(unit);
      return Promise.resolve();
    },
  };
}

function backend(overrides: Partial<HttpRadarBackendOptions>): HttpRadarBackend {
  return new HttpRadarBackend({
    origin: "http://127.0.0.1:18795",
    serviceName: "radar-ia.service",
    services: fakeServices(),
    delay: () => Promise.resolve(),
    logger: { warn: () => undefined },
    startupAttempts: 3,
    ...overrides,
  });
}

describe("HttpRadarBackend", () => {
  it("reports alive when /api/ping answers 200", async () => {
    const { fetch, calls } = fakeFetch([200]);
    assert.equal(await backend({ fetch }).isAlive(), true);
    assert.equal(calls[0]?.url, "http://127.0.0.1:18795/api/ping");
  });

  it("reports dead on network errors and HTTP errors", async () => {
    assert.equal(await backend({ fetch: fakeFetch([null]).fetch }).isAlive(), false);
    assert.equal(await backend({ fetch: fakeFetch([503]).fetch }).isAlive(), false);
  });

  it("does not touch the service when the server is already up", async () => {
    const services = fakeServices();
    assert.equal(await backend({ fetch: fakeFetch([200]).fetch, services }).ensureRunning(), true);
    assert.deepEqual(services.started, []);
  });

  it("starts the service and waits until the server answers", async () => {
    const services = fakeServices();
    const { fetch } = fakeFetch([null, null, 200]);
    assert.equal(await backend({ fetch, services }).ensureRunning(), true);
    assert.deepEqual(services.started, ["radar-ia.service"]);
  });

  it("gives up after the configured number of attempts", async () => {
    const { fetch, calls } = fakeFetch([null, null, null, null, null]);
    assert.equal(await backend({ fetch }).ensureRunning(), false);
    assert.equal(calls.length, 4); // first check + 3 startup attempts
  });

  it("still waits for the server when starting the service fails", async () => {
    const services: ServiceManager = { start: () => Promise.reject(new Error("no systemd")) };
    const { fetch } = fakeFetch([null, 200]);
    assert.equal(await backend({ fetch, services }).ensureRunning(), true);
  });

  it("sends the CSRF header when triggering a fetch", async () => {
    const { fetch, calls } = fakeFetch([200]);
    await backend({ fetch }).triggerFetch();
    const [call] = calls;
    assert.ok(call?.init, "fetch was not called with options");
    assert.equal(call.url, "http://127.0.0.1:18795/api/fetch");
    assert.equal(call.init.method, "POST");
    assert.deepEqual(call.init.headers, {
      "Content-Type": "application/json",
      "X-Radar": "1",
    });
  });

  it("fails loudly when the server rejects the fetch", async () => {
    await assert.rejects(backend({ fetch: fakeFetch([403]).fetch }).triggerFetch(), /HTTP 403/);
  });
});
