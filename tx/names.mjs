// Package identities. Advisory entries may drift without affecting Mac data or updates.
// `find` is exact text, `count` how often the file holds it, `put` its replacement in every place.
const packager = "scripts/build-desktop-artifact.ts";
const desktop = "apps/desktop/src";
const server = "apps/server/src";
const releases = "https://github.com/Coriou/txcode/releases";
const refusal =
  "Tx Code does not install official T3 Code releases. Update the Tx Code app instead.";

const seed = "apps/server/scripts/migrate-dev-db.ts";
const sqlite = "apps/server/scripts/t3-sqlite-state.ts";

// prettier-ignore
export const change = [
  { file: `${desktop}/main.ts`, find: 'if (process.argv.includes("--version")) {', count: 1, put: 'import { prepareDesktop } from "../../../tx/protect.mjs";\nif (Electron.app.isPackaged) prepareDesktop(Effect.runSync(HostProcess.Platform), NodeOS.userInfo().homedir);\nif (process.argv.includes("--version")) {', why: "Pin the home before configuration, profile locking and cache cleanup" },
  { file: `${desktop}/app/DesktopCliShim.ts`, find: "Written by T3 Code: runs the desktop app's bundled t3 CLI.", count: 1, put: "Written by Tx Code Light: runs its bundled t3 CLI.", why: "Neither app owns the other launcher" },
  { file: `${desktop}/app/DesktopCliShim.ts`, find: 'import * as Cause', count: 1, put: 'import { ownsLauncher } from "../../../../tx/protect.mjs";\nimport * as Cause', why: "Inspect the destination before reading it" },
  { file: `${desktop}/app/DesktopCliShim.ts`, find: 'const existing = yield* fs.readFileString(shimPath).pipe(Effect.option);', count: 1, put: 'if (!ownsLauncher(shimPath, MARKER)) return Option.none<string>();\n    const existing = yield* fs.readFileString(shimPath).pipe(Effect.option);', why: "Skip linked or foreign launchers" },
  // Each app prunes idle entries of this cache, so a shared one would lose the other app's.
  ...[`${desktop}/compileCache.ts`, `${server}/cliCompileCache.ts`].map((file) => ({
    file, find: '"t3code", "compile-cache"', count: 1, put: '"txcode-light", "compile-cache"', why: "Separate compile cache",
  })),
  // Check the effective home after option precedence, before deriving any paths.
  ...[[desktop + "/app/DesktopStatePaths.ts", "import * as Option", "../../../../"], [server + "/os-jank.ts", "import * as HostProcess", "../../../"], [server + "/serviceLauncher.ts", "import * as NodeChildProcess", "../../../"]].map(([file, find, root]) => ({
    file, find, count: 1, put: `import { guardHome } from "${root}tx/protect.mjs";\n${find}`, why: "Guard the selected data folder"
  })),
  { file: `${desktop}/app/DesktopStatePaths.ts`, find: 'return Option.getOrElse(normalizeConfiguredBaseDir(input.t3Home), () =>\n    input.joinPath(input.homeDirectory, ".t3"),\n  );', count: 1, put: 'return guardHome(Option.getOrElse(normalizeConfiguredBaseDir(input.t3Home), () => input.joinPath(input.homeDirectory, ".txcode-light")));', why: "Guard the desktop home" },
  { file: `${server}/os-jank.ts`, find: 'return join(yield* HostProcess.HomeDirectory, ".t3");', count: 1, put: 'return guardHome(join(yield* HostProcess.HomeDirectory, ".txcode-light"));', why: "Guard the default launcher home" },
  { file: `${server}/os-jank.ts`, find: 'return resolve(yield* expandHomePath(raw.trim()));', count: 1, put: 'return guardHome(resolve(yield* expandHomePath(raw.trim())));', why: "Guard the selected launcher home" },
  { file: `${server}/cli/pair.ts`, find: 'bases.push(worktreeHome);', count: 1, put: 'bases.push(yield* resolveBaseDir(worktreeHome));', why: "Pairing also accepts a worktree home" },
  { file: `${server}/serviceLauncher.ts`, find: 'const baseDir = options.baseDir ?? process.env.T3CODE_HOME;', count: 1, put: 'const selected = options.baseDir ?? process.env.T3CODE_HOME;\n  const baseDir = selected?.trim() ? guardHome(selected) : undefined;', why: "The service starts without the CLI parser" },
  { file: `${server}/cli/browser.ts`, find: 'home ? path.join(home, ".t3") : yield* resolveBaseDir(undefined)', count: 1, put: 'yield* resolveBaseDir(home ? path.join(home, ".txcode-light") : undefined)', why: "Data folder under sudo" },
  { file: `${server}/persistence/Migrations.ts`, find: 'if (platform !== "darwin" && platform !== "linux") return;', count: 1, put: 'if (platform !== "linux") return;', why: "Skip the parallel database read on macOS" },
  { file: "packages/shared/src/managedPolicyFile.ts", find: '    ".t3",\n', count: 1, put: '    ".txcode-light",\n', why: "Data folder, for an administrator's saved policy" },
  { file: `${desktop}/app/DesktopUserData.ts`, find: '"t3code-v2"', count: 1, put: '"txcode-light-v2"', why: "Browser profile: local storage, cookies" },
  { file: `${desktop}/app/DesktopUserData.ts`, find: '"T3 Code (Alpha)"', count: 1, put: '"Tx Code Light (Legacy)"', why: "Older profile it may read" },
  { file: `${desktop}/app/DesktopUserData.ts`, find: '{ current: "t3code-dev", legacy: "T3 Code (Dev)" }', count: 1, put: '{ current: "txcode-light-dev", legacy: "Tx Code Light (Dev)" }', why: "Development profile" },
  { file: `${desktop}/app/DesktopUserData.ts`, find: '"t3code", "Local State"', count: 1, put: '"txcode-light", "Local State"', why: "Oldest profile it may read" },
  { file: `${desktop}/app/DesktopLegacyLocalStorage.ts`, find: '["T3 Code (Alpha)", "t3code"]', count: 1, put: '["Tx Code Light (Legacy)", "txcode-light"]', why: "Older local storage it may import" },

  { file: `${desktop}/app/DesktopCliCommand.ts`, find: 'return DesktopCliCommand.of({ state, install, uninstall, addToPath, installOnFirstLaunch });', count: 1, put: 'const blocked = Effect.fail(fail("Use the bundled command at ~/.txcode-light/bin/t3.")); return DesktopCliCommand.of({ state, install: blocked, uninstall: blocked, addToPath: blocked, installOnFirstLaunch: Effect.void });', why: "Never take over a shared command or edit PATH" },
  // The Clerk bridge registers the renderer scheme as the default macOS handler.
  { file: `${desktop}/electron/ElectronProtocol.ts`, find: 'DESKTOP_PRODUCTION_SCHEME = "t3code"', count: 1, put: 'DESKTOP_PRODUCTION_SCHEME = "txcode-light"', why: "Leave the original app's link handler alone" },
  { file: `${server}/httpCors.ts`, find: '"t3code://app"', count: 1, put: '"txcode-light://app"', why: "Match the packaged renderer origin" },
  { file: "packages/shared/src/providerAuthReturnUrl.ts", find: '"t3code:"', count: 1, put: '"txcode-light:"', why: "Return to the same desktop origin" },
  // What macOS knows the app by.
  { file: packager, find: '    name: "t3code",\n    version: appVersion', count: 1, put: '    name: "txcode-light",\n    version: appVersion', why: "Separate Electron secure storage" },
  { file: packager, find: 'schemes: ["t3code", "t3code-dev"]', count: 2, put: 'schemes: ["txcode-light", "txcode-light-dev"]', why: "Leave existing URL handlers alone" },
  { file: `${desktop}/backend/DesktopBackendRecoveryDirectory.ts`, find: '"t3code-backend-recovery"', count: 1, put: '"txcode-light-backend-recovery"', why: "Private backend recovery" },
  { file: packager, find: '"com.t3tools.t3code"', count: 1, put: '"net.coriou.txcodelight"', why: "Bundle id: permissions and login items" },
  { file: packager, find: '"T3 Code (Nightly)"', count: 1, put: '"Tx Code Light"', why: "App file name" },
  { file: packager, find: '?? "T3 Code")', count: 1, put: '?? "Tx Code Light")', why: "App file name, fallback" },
  { file: "apps/desktop/package.json", find: '"productName": "T3 Code (Beta)"', count: 1, put: '"productName": "Tx Code Light"', why: "App file name, stable" },
  { file: packager, find: '"T3-Code-${version}-${arch}.${ext}"', count: 1, put: '"Tx-Code-Light-${version}-${arch}.${ext}"', why: "Download name the updater script expects" },
  { file: `${desktop}/app/DesktopEnvironment.ts`, find: 'isDevelopment ? "com.t3tools.t3code.dev" : "com.t3tools.t3code"', count: 1, put: 'isDevelopment ? "net.coriou.txcodelight.dev" : "net.coriou.txcodelight"', advisory: true, why: "Windows app id" },

  // The background service, so that ours never replaces the official one.
  { file: `${server}/cloud/bootService.ts`, find: 'BOOT_SERVICE_NAME = "t3code"', count: 1, put: 'BOOT_SERVICE_NAME = "txcode-light"', why: "Service name" },
  { file: `${server}/cloud/bootService.ts`, find: '"com.t3tools.t3code.service"', count: 1, put: '"net.coriou.txcodelight.service"', why: "launchd label" },
  { file: `${server}/cloud/bootService.ts`, find: "status t3code.service", count: 1, put: "status txcode-light.service", why: "The command shown must name our service" },
  { file: `${server}/cli/update.ts`, find: '"/t3code.service"', count: 1, put: '"/txcode-light.service"', why: "How it recognises its own service" },

  // Serialize the first import across tabs where Web Locks are available.
  { file: "apps/web/src/localApi.ts", find: "return readBrowserClientSettings();", count: 1, put: 'return navigator.locks ? navigator.locks.request("txcode:alerts:v1", readBrowserClientSettings) : readBrowserClientSettings();', why: "One browser import at a time" },
  // Check legacy browser choices before upstream can discard them.
  { file: "apps/web/src/clientPersistenceStorage.ts", find: 'import { getLocalStorageItem,', count: 1, put: 'import { importAlerts } from "./tx/alerts";\nimport { getLocalStorageItem,', why: "Browser alert import" },
  ...["return getLocalStorageItem", "setLocalStorageItem"].map((call) => ({
    file: "apps/web/src/clientPersistenceStorage.ts", find: `  ${call}(CLIENT_SETTINGS_STORAGE_KEY,`, count: 1, put: `  importAlerts(CLIENT_SETTINGS_STORAGE_KEY);\n  ${call}(CLIENT_SETTINGS_STORAGE_KEY,`, why: "Import before reading or writing settings"
  })),

  // Behaviour.
  { file: "packages/contracts/src/settings.ts", find: 'DEFAULT_TELEMETRY_TIER: TelemetryTier = "minimal"', count: 1, put: 'DEFAULT_TELEMETRY_TIER: TelemetryTier = "off"', why: "Telemetry off unless chosen" },
  { file: `${desktop}/updates/DesktopUpdates.ts`, find: "const policy = yield* DesktopUpdatePolicy.DesktopUpdatePolicy;", count: 1, put: `const policy: DesktopUpdatePolicy.UpdatePolicy = { mode: "off", feedUrl: undefined, allowNightly: false, message: "${refusal}" };`, why: "Disable all desktop feeds, including mock and managed" },
  { file: `${server}/policy/managedUpdates.ts`, find: "const updates = document?.limits?.updates;", count: 1, put: `return "${refusal}";\n  const updates = document?.limits?.updates;`, why: "Refuse CLI and server updates before looking for a version" },
  { file: `${server}/cloud/pinnedRuntime.ts`, find: "pinnedRuntimeInstallLock.withPermit(installPinnedRuntime(input))", count: 1, put: 'Effect.fail(new PinnedRuntimeInstallError({ step: "installing a standalone CLI in Tx Code" }))', why: "No local service runtime install, even from cache" },
  { file: `${server}/cli/install.ts`, find: 'if (!(yield* HostProcess.IsExecutable)) return Option.none();', count: 1, put: "return Option.none();", why: "Never offer or install a standalone runtime" },
  { file: `${server}/cli/install.ts`, find: 'reason: `Only the standalone t3 can install itself. Use \\`${script}\\`, or Settings in the desktop app.`,', count: 1, put: 'reason: "Tx Code does not use the official installer. Use ~/.txcode-light/bin/t3.",', why: "Point to the bundled command" },
  { file: `${desktop}/app/DesktopStartupRecovery.ts`, find: "https://github.com/pingdotgg/t3code/releases", count: 1, put: releases, why: "Startup recovery" },
  { file: "apps/web/src/branding.ts", find: "https://t3.codes/download", count: 1, put: releases, why: "App download" },
  { file: "apps/web/src/lib/bootError.ts", find: "https://t3.codes/download", count: 1, put: releases, why: "Boot recovery" },
  { file: "apps/web/src/lib/bootError.ts", find: "github.com/pingdotgg/t3code/issues/new", count: 1, put: "github.com/Coriou/txcode/issues/new", why: "Boot error reports" },
  { file: "apps/web/src/lib/bootError.ts", find: "npx t3 triage", count: 1, put: "t3 triage", why: "Use the installed command" },

  // Developer commands in a renamed checkout. Never redirect a source database.
  ...[seed, sqlite].map((file) => ({ file, find: 'import * as NodeOS from "node:os";', count: 1, put: 'import * as NodeOS from "node:os";\nimport { protectedDatabase } from "../../../tx/protect.mjs";', why: "Protect both homes in development tools" })),
  { file: seed, find: 'const liveDatabase = path.join(sharedHome, "userdata", "statev2.sqlite");', count: 1, put: 'if (protectedDatabase(databasePath)) return yield* new MigrateDevDbSharedHomeError();\n  const liveDatabase = path.join(sharedHome, "userdata", "statev2.sqlite");', why: "No pruning live data" },
  { file: seed, find: 'const lockPath = path.join(stateDir, "migrate-dev-db-lock.sqlite");', count: 1, put: 'const lockPath = path.join(stateDir, "migrate-dev-db-lock.sqlite");\n  if ([databasePath, snapshotPath, lockPath].some(protectedDatabase)) return yield* new MigrateDevDbSharedHomeError();', why: "No seeding live data" },
  { file: sqlite, find: 'if (input.operation === "exec") {', count: 1, put: 'if (input.operation === "exec") {\n    if (protectedDatabase(databasePath)) return yield* new SqliteStateSharedHomeMutationError();', why: "No writes to live data" },

  // Visible names that carry no translation.
  { file: packager, find: '"T3 Code connects to devices', count: 1, put: '"Tx Code connects to devices', advisory: true, why: "Permission text" },
  { file: packager, find: '"Commands you run in T3 Code', count: 3, put: '"Commands you run in Tx Code', advisory: true, why: "Permission texts" },
  { file: packager, find: '"T3 Code captures the active window', count: 1, put: '"Tx Code captures the active window', advisory: true, why: "Permission text" },
  { file: packager, find: '"T3 Code lets commands run', count: 3, put: '"Tx Code lets commands run', advisory: true, why: "Permission texts" },
  { file: packager, find: '"T3 Code transcribes', count: 1, put: '"Tx Code transcribes', advisory: true, why: "Permission text" },
  { file: packager, find: 'name: "T3 Code",\n          schemes', count: 2, put: 'name: "Tx Code Light",\n          schemes', advisory: true, why: "Name shown for links" },
  { file: `${desktop}/app/DesktopEnvironment.ts`, find: 'APP_BASE_NAME = "T3 Code"', count: 1, put: 'APP_BASE_NAME = "Tx Code Light"', why: "Window and menu" },
  { file: `${desktop}/backend/DesktopLocalEnvironmentAuth.ts`, find: '"T3 Code Desktop"', count: 1, put: '"Tx Code Light Desktop"', advisory: true, why: "Name in the list of connected devices" },
  { file: "apps/web/src/branding.ts", find: '?? "T3 Code"', count: 1, put: '?? "Tx Code Light"', why: "Name in a browser" },
  { file: "apps/web/src/components/t3WordmarkPath.ts", find: "ZM86.7253 93.96C82.832 93.96 78.9653 93.4533 75.1253 92.44C71.2853 91.3733 68.032 89.88 65.3653 87.96L70.4053 78.04C72.5386 79.5867 75.0186 80.8133 77.8453 81.72C80.672 82.6267 83.5253 83.08 86.4053 83.08C89.6586 83.08 92.2186 82.44 94.0853 81.16C95.952 79.88 96.8853 78.12 96.8853 75.88C96.8853 73.7467 96.0586 72.0667 94.4053 70.84C92.752 69.6133 90.0853 69 86.4053 69H80.4853V60.44L96.0853 42.76L97.5253 47.4H68.1653V37H107.365V45.4L91.8453 63.08L85.2853 59.32H89.0453C95.9253 59.32 101.125 60.8667 104.645 63.96C108.165 67.0533 109.925 71.0267 109.925 75.88C109.925 79.0267 109.099 81.9867 107.445 84.76C105.792 87.48 103.259 89.6933 99.8453 91.4C96.432 93.1067 92.0586 93.96 86.7253 93.96Z", count: 1, put: "ZM65.925 51H81.565L109.925 93H94.285ZM65.925 93L94.285 51H109.925L81.565 93Z", why: "Logo in the sidebar: the 3 becomes an x" },
  { file: "apps/web/src/components/sidebar/SidebarChrome.tsx", find: 'aria-label="T3"', count: 1, put: 'aria-label="Tx"', why: "The logo, read aloud" },
  { file: "apps/web/vite.config.ts", find: 'baseName: "T3 Code"', count: 1, put: 'baseName: "Tx Code Light"', why: "Browser tab" },
  { file: "apps/web/index.html", find: "T3 Code", count: 4, put: "Tx Code Light", why: "Start screen" },
  { file: "apps/web/public/manifest.webmanifest", find: '"T3 Code"', count: 2, put: '"Tx Code Light"', advisory: true, why: "Name on a phone's home screen" },
  { file: "apps/desktop/resources/dmg/dmg-background-latest.svg", find: "T3 Code", count: 1, put: "Tx Code Light", advisory: true, why: "Installer window" },
];

// Changing one of these loses data, breaks a link or breaks another machine.
// prettier-ignore
export const leave = [
  { file: "apps/web/src/cloud/dpop.ts", find: 'DPOP_DATABASE_NAME = "t3code:cloud-auth"', count: 1, why: "Sign-in database" },
  { file: "apps/web/src/cloud/dpop.ts", find: 'DPOP_KEY_ID = "relay-dpop-proof-key"', count: 1, why: "Sign-in key" },
  { file: `${desktop}/preview/BrowserSession.ts`, find: '"persist:t3code-preview-"', count: 1, why: "Browser tabs' cookies" },
  { file: "apps/web/src/clientPersistenceStorage.ts", find: '"t3code:client-settings:v1"', count: 1, why: "Settings saved in a browser" },
  { file: `${desktop}/app/DesktopConnectionCatalogStore.ts`, find: '"connection-catalog.json"', count: 1, why: "Saved connections" },
];

// Every line left with a guarded name, by file. `lines` is a fingerprint of their text:
// a new or altered one stops the script, which prints them and the value to write here.
export const guard =
  /(?<![\w)\]?.])\.t3(?![\w-])|\.t3-(?:data|home|profile|state|auth|config|v\d)|t3code-v\d|t3code:[\w:-]*(?:auth|session|sign-?in|token|key)|com\.t3tools/;
// prettier-ignore
export const guarded = [
  { file: seed, lines: "7-efae7cc3", why: "Development database and its source" },
  { file: sqlite, lines: "2-eb96ac56", why: "Development database" },
  { file: "apps/web/src/cloud/dpop.ts", lines: "1-38f40af0", why: "Sign-in database" },
  { file: "apps/web/src/components/onboarding/DesktopSignInStep.tsx", lines: "1-9875ded5", advisory: true, why: "Sign-in prompt" },
  { file: "apps/desktop/resources/linux/com.t3tools.t3code.metainfo.xml", lines: "2-e4646ac5", advisory: true, why: "Linux only" },
  { file: "apps/desktop/src/app/DesktopEarlyElectronStartup.ts", lines: "1-e28ec16b", advisory: true, why: "Linux only" },
  { file: "apps/desktop/src/snapShot/KdeSnapShot.ts", lines: "1-da96d510", advisory: true, why: "Linux only" },
  { file: "apps/desktop/src/snapShot/linuxCaptureSession.ts", lines: "1-f951d4f4", advisory: true, why: "Linux only" },
  { file: "apps/desktop/src/wsl/DesktopWslEnvironment.ts", lines: "1-ed1bbd10", advisory: true, why: "Inside Windows' Linux" },
  { file: "apps/desktop/src/wsl/wslCliCommand.ts", lines: "1-4cc27797", advisory: true, why: "Inside Windows' Linux" },
  { file: "apps/server/src/device/SshDeviceHost.ts", lines: "1-d971afc7", why: "Folder on the other machine" },
  { file: "apps/server/src/device/sshDevice.raw.cjs", lines: "1-3fe3fb21", why: "Folder on the other machine" },
  { file: "packages/ssh/src/tunnel.ts", lines: "12-50e7dfc4", why: "Folder on the other machine, shared with the official app" },
  { file: "apps/server/src/policy/policyTemplates.ts", lines: "3-91b6bde9", why: "Administrators' policies" },
  { file: "packages/shared/src/managedPolicyFile.ts", lines: "1-783e5f6b", why: "Administrators' policies" },
  { file: "apps/server/src/project/AgentSessionScanner.ts", lines: "1-e69c3e8a", why: "Recognises the official app's worktrees" },
  { file: "apps/server/src/workflows/Workflows.ts", lines: "1-f7d6a9ab", advisory: true, why: "Help text" },
  { file: "packages/contracts/src/t3ProjectFile.ts", lines: "1-d8be1771", advisory: true, why: "Folder inside a project" },
  { file: "packages/shared/src/devHome.ts", lines: "1-3b3c2b3e", why: "Folder inside a project" },
  { file: "apps/web/public/.well-known/apple-app-site-association.json", lines: "3-f7eda0f7", advisory: true, why: "The phone app" },
  { file: "apps/web/public/.well-known/assetlinks.json", lines: "4-3b54c594", advisory: true, why: "The phone app" },
  { file: "apps/web/src/components/settings/MobileAppSettingsRow.tsx", lines: "1-89e786ce", advisory: true, why: "The phone app" },
  { file: "packages/client-runtime/src/appStore.ts", lines: "1-a4035905", advisory: true, why: "The phone app" },
  { file: "scripts/build-desktop-artifact.ts", lines: "2-b87b2f0d", advisory: true, why: "Linux only" },
];

// Ours, copied over upstream's.
const web = "assets/prod/t3-black-web";
// prettier-ignore
export const icons = [
  ["app.png", "assets/prod/black-macos-1024.png"],
  ["favicon.ico", `${web}-favicon.ico`, "apps/web/public/favicon.ico"],
  ["favicon-16x16.png", `${web}-favicon-16x16.png`, "apps/web/public/favicon-16x16.png"],
  ["favicon-32x32.png", `${web}-favicon-32x32.png`, "apps/web/public/favicon-32x32.png"],
  ["apple-touch-180.png", `${web}-apple-touch-180.png`, "apps/web/public/apple-touch-icon.png"],
  ["icon-192x192.png", `${web}-icon-192x192.png`, "apps/web/public/icon-192x192.png"],
  ["icon-512x512.png", `${web}-icon-512x512.png`, "apps/web/public/icon-512x512.png"],
];
