import { useLocale } from "gt-react";
import { useState, useSyncExternalStore } from "react";

import { SettingsRow } from "../components/settings/settingsLayout";
import {
  Select,
  SelectItem,
  SelectPopup,
  SelectTrigger,
  SelectValue,
} from "../components/ui/select";
import { Switch } from "../components/ui/switch";
import {
  ALERT_KINDS,
  alertProblem,
  currentChoices,
  FOCUS_RULES,
  saveChoice,
  subscribeChoices,
} from "./alerts";

// Our own words: upstream's translations are looked up by its English text and cannot hold these.
const ENGLISH = {
  completed: "Completion alerts",
  failed: "Failure alerts",
  approval: "Approval alerts",
  input: "Question alerts",
  which: "Show a system alert for this. Sounds and in-app messages are not affected.",
  focus: "Alerts and the active window",
  when: "When a system alert may appear.",
  always: "Always",
  unfocused: "When unfocused",
  "unfocused-or-different-thread": "When unfocused or viewing another thread",
  recovery:
    "Settings are read-only. Quit, keep both settings files, restore a verified copy and restart.",
  browser:
    "Settings are read-only. Preserve both storage entries, restore a verified copy and reload.",
  failedToSave: "This choice could not be saved.",
};
const FRENCH: typeof ENGLISH = {
  completed: "Alertes de fin",
  failed: "Alertes d’échec",
  approval: "Alertes d’approbation",
  input: "Alertes de question",
  which: "Affiche une alerte système. Les sons et les messages dans l’app ne changent pas.",
  focus: "Alertes selon la fenêtre active",
  when: "Quand une alerte système peut apparaître.",
  always: "Toujours",
  unfocused: "Quand la fenêtre est inactive",
  "unfocused-or-different-thread": "Quand la fenêtre est inactive ou qu’un autre fil est ouvert",
  recovery:
    "Réglages en lecture seule. Quittez, gardez les deux fichiers, restaurez une copie vérifiée puis relancez.",
  browser:
    "Réglages en lecture seule. Gardez les deux entrées, restaurez une copie vérifiée puis rechargez.",
  failedToSave: "Ce choix n’a pas pu être enregistré.",
};

export function AlertSettings() {
  const words = useLocale().startsWith("fr") ? FRENCH : ENGLISH;
  const choices = useSyncExternalStore(subscribeChoices, currentChoices);
  const [failed, setFailed] = useState(false);
  const problem = alertProblem();
  if (problem) {
    return (
      <p role="alert">
        <strong>{problem}</strong> {problem.endsWith(".json") ? words.recovery : words.browser}
      </p>
    );
  }
  const change = (...args: Parameters<typeof saveChoice>) => {
    setFailed(false);
    saveChoice(...args).catch(() => setFailed(true));
  };

  return (
    <>
      {ALERT_KINDS.map((kind) => (
        <SettingsRow
          key={kind}
          title={words[kind]}
          description={words.which}
          control={
            <Switch
              checked={choices.kinds[kind]}
              onCheckedChange={(checked) => change(kind, checked)}
              aria-label={words[kind]}
            />
          }
        />
      ))}
      <SettingsRow
        title={words.focus}
        description={failed ? words.failedToSave : words.when}
        control={
          <Select
            value={choices.focus}
            onValueChange={(value) => {
              const focus = FOCUS_RULES.find((rule) => rule === value);
              if (focus) change("focus", focus);
            }}
          >
            <SelectTrigger size="sm" className="w-full sm:w-56" aria-label={words.focus}>
              <SelectValue>{words[choices.focus]}</SelectValue>
            </SelectTrigger>
            <SelectPopup align="end" alignItemWithTrigger={false}>
              {FOCUS_RULES.map((rule) => (
                <SelectItem key={rule} hideIndicator value={rule}>
                  {words[rule]}
                </SelectItem>
              ))}
            </SelectPopup>
          </Select>
        }
      />
    </>
  );
}
