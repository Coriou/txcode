// Fork-local: Oh My Pi keeps its native harness; upstream owns ACP orchestration.
import { OmpSettings, ProviderDriverKind } from "@t3tools/contracts";
import * as HostProcess from "@t3tools/shared/HostProcess";
import { resolveSelfInvocation } from "@t3tools/shared/nodeRuntime";
import type * as SecureRandom from "effect/crypto/SecureRandom";
import * as Effect from "effect/Effect";
import * as FileSystem from "effect/FileSystem";
import * as Path from "effect/Path";
import * as Schema from "effect/Schema";
import { ChildProcessSpawner } from "effect/process";
import * as AcpErrors from "effect-acp/errors";

import { makeAcpNativeLoggerFactory } from "@t3tools/provider-acp/server/nativeLogging";
import { acpPermissionDisposition } from "@t3tools/provider-acp/server/clientPolicy";
import {
  acpContentBlockDisplayText,
  parsePermissionRequest,
} from "@t3tools/provider-acp/server/runtimeModel";
import {
  applyOmpRequestedSessionConfiguration,
  buildOmpElicitationContent,
  makeOmpAcpRuntime,
  ompElicitationQuestions,
  selectAutoApprovedOmpPermissionOption,
  selectOmpPermissionOptionId,
  shouldAutoApproveOmpPermission,
} from "../../provider/acp/OmpAcpSupport.ts";
import * as AcpSessionRuntime from "@t3tools/provider-acp/server/AcpSessionRuntime";
import * as ProviderEventLoggers from "@t3tools/provider-core/server/ProviderEventLoggers";
import { mergeProviderInstanceEnvironment } from "@t3tools/provider-core/server/instanceEnvironment";
import * as ServerConfigModule from "../../config.ts";
import {
  openRouterUpstreamsFromSetting,
  resolvePinnedUpstream,
  ompOpenRouterRoutingPaths,
  prepareOmpOpenRouterRouting,
  writeOmpOpenRouterPin,
  type OmpOpenRouterRoutingPaths,
} from "../../provider/acp/OmpOpenRouterRouting.ts";
import type * as IdAllocator from "@t3tools/provider-core/server/IdAllocator";
import * as McpProviderSessions from "@t3tools/provider-core/server/McpProviderSessions";
import type * as ProviderHost from "@t3tools/provider-core/server/ProviderHost";
import { makeProviderFailure } from "@t3tools/provider-core/server/failure";
import {
  ProviderAdapterDriverCreateError,
  type ProviderAdapterDriver,
  type ProviderAdapterDriverCreateInput,
} from "@t3tools/provider-core/server/adapterDriver";
import {
  AcpProviderCapabilitiesV2,
  makeAcpAdapterV2,
  type AcpAdapterV2Flavor,
} from "@t3tools/provider-acp/server/adapter";

/** @public */
export const OMP_PROVIDER = ProviderDriverKind.make("omp");
const DEFAULT_OMP_SETTINGS = Schema.decodeSync(OmpSettings)({});
const isAcpRequestError = Schema.is(AcpErrors.AcpRequestError);
const EMPTY_RESPONSE_MESSAGE =
  "The agent returned no response content (empty completions from the model). Retry the turn or switch models.";

export interface OmpAdapterV2Options extends Omit<
  Parameters<typeof makeAcpAdapterV2>[0],
  "flavor"
> {
  readonly settings: OmpSettings;
  readonly environment: NodeJS.ProcessEnv;
  readonly childProcessSpawner: ChildProcessSpawner.ChildProcessSpawner["Service"];
  readonly makeRuntime?: AcpAdapterV2Flavor["makeRuntime"];
  readonly openRouterRouting?: OmpOpenRouterRoutingPaths | undefined;
  /** Pin writer; the adapter must not depend on the filesystem service. */
  readonly writeRoutingPin?: (input: {
    readonly sessionId: string;
    readonly model: string;
    readonly upstream: string | undefined;
  }) => Effect.Effect<void>;
}

/** Count root assistant output on the native transport, including frames before RPC settlement. */
function withOmpCompletionCheck(runtime: AcpSessionRuntime.AcpSessionRuntime["Service"]) {
  let sessionId: string | undefined;
  let promptActive = false;
  let producedContent = false;
  const rememberSession = (started: AcpSessionRuntime.AcpSessionRuntimeStartResult) =>
    Effect.sync(() => {
      sessionId = started.sessionId;
    });
  return {
    ...runtime,
    start: () => runtime.start().pipe(Effect.tap(rememberSession)),
    loadSession: (...args: Parameters<typeof runtime.loadSession>) =>
      runtime.loadSession(...args).pipe(Effect.tap(rememberSession)),
    resumeSession: (...args: Parameters<typeof runtime.resumeSession>) =>
      runtime.resumeSession(...args).pipe(Effect.tap(rememberSession)),
    handleSessionUpdate: (handler: Parameters<typeof runtime.handleSessionUpdate>[0]) =>
      runtime.handleSessionUpdate((notification) =>
        Effect.gen(function* () {
          if (
            promptActive &&
            notification.sessionId === sessionId &&
            notification.update.sessionUpdate === "agent_message_chunk" &&
            (acpContentBlockDisplayText(notification.update.content)?.length ?? 0) > 0
          )
            producedContent = true;
          yield* handler(notification);
        }),
      ),
    prompt: Effect.fn("OmpAdapterV2.prompt")(
      function* (...args: Parameters<typeof runtime.prompt>) {
        promptActive = true;
        producedContent = false;
        const result = yield* runtime.prompt(...args);
        if (result.stopReason !== "cancelled" && !producedContent) {
          return yield* new AcpErrors.AcpRequestError({
            code: -32603,
            errorMessage: EMPTY_RESPONSE_MESSAGE,
            method: "session/prompt",
          });
        }
        return result;
      },
      Effect.ensuring(
        Effect.sync(() => {
          promptActive = false;
        }),
      ),
    ),
  } satisfies AcpSessionRuntime.AcpSessionRuntime["Service"];
}

/** @public */
export function makeOmpAcpAdapterFlavor(options: OmpAdapterV2Options): AcpAdapterV2Flavor {
  // A stored pin the settings no longer offer must not keep routing requests.
  const configuredUpstreams = openRouterUpstreamsFromSetting(options.settings.openrouterUpstreams);
  return {
    driver: OMP_PROVIDER,
    runtimeHarness: "Oh My Pi",
    capabilities: {
      ...AcpProviderCapabilitiesV2,
      sessions: { ...AcpProviderCapabilitiesV2.sessions, supportsModelSwitchInSession: true },
      threads: { ...AcpProviderCapabilitiesV2.threads, canRollbackThread: false },
    },
    preparePrompt: ({ prompt }) => prompt,
    appendRuntimeInstructions: false,
    promptFailure: (cause) =>
      makeProviderFailure({
        cause,
        ...(isAcpRequestError(cause)
          ? { message: cause.errorMessage, code: String(cause.code) }
          : {}),
      }),
    permissionDisposition: (policy, request) =>
      policy.approvalPolicy !== undefined || policy.sandboxPolicy !== undefined
        ? acpPermissionDisposition(policy, request)
        : shouldAutoApproveOmpPermission(policy.runtimeMode, parsePermissionRequest(request))
          ? "allow"
          : "ask",
    selectPermissionOptionId: selectOmpPermissionOptionId,
    selectAutoApprovedPermissionOption: selectAutoApprovedOmpPermissionOption,
    extractElicitationForm: (request) => {
      if (!("requestedSchema" in request)) return undefined;
      const questions = ompElicitationQuestions({
        message: request.message,
        requestedSchema: request.requestedSchema,
      });
      if (questions.length === 0) return undefined;
      return {
        questions: questions.map(({ question }) => question),
        respond: (answers) => ({
          action: "accept",
          content: buildOmpElicitationContent(questions, answers),
        }),
      };
    },
    applyModelSelection: ({ runtime, startResult, modelSelection }) =>
      applyOmpRequestedSessionConfiguration({
        runtime,
        modelSelection,
        mapError: ({ cause }) => cause,
      }).pipe(
        Effect.tap(() =>
          options.writeRoutingPin === undefined
            ? Effect.void
            : options.writeRoutingPin({
                sessionId: startResult.sessionId,
                model: modelSelection.model,
                upstream: resolvePinnedUpstream(modelSelection.options, configuredUpstreams),
              }),
        ),
        Effect.as(modelSelection.model === "default" ? undefined : modelSelection.model),
      ),
    makeRuntime: (input) =>
      (
        options.makeRuntime?.(input) ??
        makeOmpAcpRuntime({
          ...input,
          ompSettings: options.settings,
          ...(options.openRouterRouting === undefined
            ? {}
            : { openRouterRouting: options.openRouterRouting }),
          environment: { ...options.environment, ...input.processEnvironment },
          runtimeMode:
            input.runtimePolicy.approvalPolicy === undefined &&
            input.runtimePolicy.sandboxPolicy === undefined
              ? input.runtimePolicy.runtimeMode
              : "approval-required",
          childProcessSpawner: options.childProcessSpawner,
        })
      ).pipe(Effect.map(withOmpCompletionCheck)),
  };
}

export const makeOmpAdapterV2 = Effect.fn("makeOmpAdapterV2")(function* (
  options: OmpAdapterV2Options,
) {
  return yield* makeAcpAdapterV2({
    instanceId: options.instanceId,
    flavor: makeOmpAcpAdapterFlavor(options),
    selfInvocation: options.selfInvocation,
    ...(options.clientTerminals === undefined ? {} : { clientTerminals: options.clientTerminals }),
    ...(options.nativeLogging === undefined ? {} : { nativeLogging: options.nativeLogging }),
    ...(options.continuationRequests === undefined
      ? {}
      : { continuationRequests: options.continuationRequests }),
    ...(options.testHooks === undefined ? {} : { testHooks: options.testHooks }),
  });
});

export type OmpAdapterV2DriverEnv =
  | ServerConfigModule.ServerConfig
  | ChildProcessSpawner.ChildProcessSpawner
  | SecureRandom.SecureRandom
  | FileSystem.FileSystem
  | Path.Path
  | IdAllocator.IdAllocatorV2
  | ProviderEventLoggers.ProviderEventLoggers
  | ProviderHost.ProviderHost
  | McpProviderSessions.McpProviderSessions;

/**
 * OpenRouter routing is opt-in: with no upstreams configured nothing is spawned
 * or loaded, so OMP keeps its stock behaviour. A state dir that cannot hold the
 * artifacts disables the feature instead of failing the whole provider.
 */
const prepareOpenRouterRouting = Effect.fn("OmpAdapterV2.prepareOpenRouterRouting")(function* (
  setting: string | null | undefined,
): Effect.fn.Return<
  Pick<OmpAdapterV2Options, "openRouterRouting" | "writeRoutingPin">,
  never,
  ServerConfigModule.ServerConfig | FileSystem.FileSystem | Path.Path
> {
  if (openRouterUpstreamsFromSetting(setting).length === 0) return {};
  const serverConfig = yield* ServerConfigModule.ServerConfig;
  const fileSystem = yield* FileSystem.FileSystem;
  const path = yield* Path.Path;
  const openRouterRouting = yield* ompOpenRouterRoutingPaths(serverConfig.stateDir);
  const prepared = yield* Effect.result(prepareOmpOpenRouterRouting(openRouterRouting));
  if (prepared._tag === "Failure") {
    yield* Effect.logWarning(
      "Disabling Oh My Pi OpenRouter routing: routing artifacts unavailable",
      {
        cause: prepared.failure,
      },
    );
    return {};
  }
  return {
    openRouterRouting,
    // A failed pin write leaves the turn unpinned; failing the turn over a
    // filesystem hiccup is worse, and the warning names the cause.
    writeRoutingPin: (pin: {
      readonly sessionId: string;
      readonly model: string;
      readonly upstream: string | undefined;
    }) =>
      writeOmpOpenRouterPin({ paths: openRouterRouting, ...pin }).pipe(
        Effect.provideService(FileSystem.FileSystem, fileSystem),
        Effect.provideService(Path.Path, path),
        Effect.catchCause((cause) =>
          Effect.logWarning("Failed to write Oh My Pi OpenRouter pin", { cause }),
        ),
      ),
  };
});

export const OmpAdapterV2Driver: ProviderAdapterDriver<OmpSettings, OmpAdapterV2DriverEnv> = {
  driverKind: OMP_PROVIDER,
  configSchema: OmpSettings,
  defaultConfig: (): OmpSettings => DEFAULT_OMP_SETTINGS,
  create: Effect.fn("OmpAdapterV2Driver.create")(
    function* (input: ProviderAdapterDriverCreateInput<OmpSettings>) {
      const hostEnvironment = yield* HostProcess.Environment;
      const eventLoggers = yield* ProviderEventLoggers.ProviderEventLoggers;
      const makeNativeLogger = yield* makeAcpNativeLoggerFactory();
      const routing = yield* prepareOpenRouterRouting(input.config.openrouterUpstreams);
      return yield* makeOmpAdapterV2({
        ...routing,
        instanceId: input.instanceId,
        settings: { ...input.config, enabled: input.enabled },
        environment: yield* mergeProviderInstanceEnvironment(input.environment, hostEnvironment),
        childProcessSpawner: yield* ChildProcessSpawner.ChildProcessSpawner,
        selfInvocation: yield* resolveSelfInvocation(),
        nativeLogging: (threadId) =>
          makeNativeLogger({
            nativeEventLogger: eventLoggers.native,
            provider: OMP_PROVIDER,
            threadId,
          }),
      });
    },
    (effect, input) =>
      effect.pipe(
        Effect.mapError(
          (cause) =>
            new ProviderAdapterDriverCreateError({
              driver: OMP_PROVIDER,
              instanceId: input.instanceId,
              detail: "Failed to create Oh My Pi ACP adapter.",
              cause,
            }),
        ),
      ),
  ),
};
