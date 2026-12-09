import { Switch } from "../ui/switch";
import type { NotificationFocusRule } from "@t3tools/contracts";
import { settlePromise } from "@t3tools/client-runtime/state/runtime";
import { useGT, useMessages } from "gt-react";
import { useState } from "react";

import {
  hasDesktopNotifications,
  hasNotificationSound,
  NOTIFICATION_MODE_LABELS,
  unlockNotificationAudio,
} from "../../threadNotifications";
import { Select, SelectItem, SelectPopup, SelectTrigger, SelectValue } from "../ui/select";
import { SettingsRow } from "./settingsLayout";
import { useSearchableSetting } from "./settingsSearch";
import { useScopedSettings, useUpdateScopedSettings } from "./useScopedSettings";

export function NotificationSettings() {
  const searchableSetting = useSearchableSetting();
  const gt = useGT();
  const m = useMessages();
  const settings = useScopedSettings();
  const mode = settings.notificationMode;
  const updateSettings = useUpdateScopedSettings();
  const [permissionMessage, setPermissionMessage] = useState<string | null>(null);
  const [requesting, setRequesting] = useState(false);

  return (
    <>
      <SettingsRow
        {...searchableSetting("thread-notifications")}
        description={
          permissionMessage ??
          gt`System alerts when a thread finishes, fails, or needs input or approval. Applies to this device while Tx Code is open.`
        }
        control={
          <Select
            value={mode}
            disabled={requesting}
            onValueChange={async (value) => {
              if (
                value !== "off" &&
                value !== "notifications" &&
                value !== "sound" &&
                value !== "notifications-and-sound"
              )
                return;
              setPermissionMessage(null);
              if (hasNotificationSound(value)) unlockNotificationAudio();
              if (hasDesktopNotifications(value)) {
                if (typeof Notification === "undefined" || !window.isSecureContext) {
                  setPermissionMessage(
                    gt`Notifications need a supported browser over HTTPS, or the desktop app. Sound only is still available.`,
                  );
                  return;
                }
                setRequesting(true);
                const permission = await settlePromise(() => Notification.requestPermission());
                setRequesting(false);
                if (permission._tag === "Failure") {
                  setPermissionMessage(
                    gt`Notifications are unavailable in this browser. Sound only is still available.`,
                  );
                  return;
                }
                if (permission.value !== "granted") {
                  setPermissionMessage(
                    gt`Allow notifications in your browser or system settings, then choose this option again. Sound only is still available.`,
                  );
                  return;
                }
              }
              updateSettings({ notificationMode: value });
            }}
          >
            <SelectTrigger
              size="sm"
              className="w-full sm:w-56"
              aria-label={gt`Thread notifications`}
            >
              <SelectValue>{m(NOTIFICATION_MODE_LABELS[mode])}</SelectValue>
            </SelectTrigger>
            <SelectPopup align="end" alignItemWithTrigger={false}>
              {Object.entries(NOTIFICATION_MODE_LABELS).map(([value, label]) => (
                <SelectItem key={value} hideIndicator value={value}>
                  {m(label)}
                </SelectItem>
              ))}
            </SelectPopup>
          </Select>
        }
      />
      {(
        [
          ["notifyOnTurnCompleted", gt`Completion alerts`, "notify-turn-completed"],
          ["notifyOnFailure", gt`Failure alerts`, "notify-failures"],
          ["notifyOnApprovalRequested", gt`Approval alerts`, "notify-approval-requests"],
          ["notifyOnUserInputRequested", gt`Input alerts`, "notify-input-requests"],
        ] as const
      ).map(([key, label, id]) => (
        <SettingsRow
          key={key}
          {...searchableSetting(id)}
          title={label}
          description={gt`Choose which events show system notifications.`}
          control={
            <Switch
              checked={settings[key]}
              onCheckedChange={(checked) =>
                updateSettings({ [key]: checked, notificationForegroundKinds: null })
              }
              aria-label={label}
            />
          }
        />
      ))}
      <SettingsRow
        {...searchableSetting("notification-focus-rule")}
        title={gt`Alert focus`}
        description={gt`When system notifications can appear.`}
        control={
          <Select
            value={settings.notificationFocusRule}
            onValueChange={(value) => {
              if (
                value === "always" ||
                value === "unfocused" ||
                value === "unfocused-or-different-thread"
              )
                updateSettings({ notificationFocusRule: value, notificationForegroundKinds: null });
            }}
          >
            <SelectTrigger size="sm" aria-label={gt`Alert focus`}>
              <SelectValue>
                {
                  (
                    {
                      always: gt`Always`,
                      unfocused: gt`When unfocused`,
                      "unfocused-or-different-thread": gt`When unfocused or viewing another thread`,
                    } satisfies Record<NotificationFocusRule, string>
                  )[settings.notificationFocusRule]
                }
              </SelectValue>
            </SelectTrigger>
            <SelectPopup>
              {Object.entries({
                always: gt`Always`,
                unfocused: gt`When unfocused`,
                "unfocused-or-different-thread": gt`When unfocused or viewing another thread`,
              }).map(([value, label]) => (
                <SelectItem key={value} value={value}>
                  {label}
                </SelectItem>
              ))}
            </SelectPopup>
          </Select>
        }
      />
    </>
  );
}
