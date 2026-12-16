import { ButtonItem, Field, PanelSection, PanelSectionRow, Router, staticClasses } from "@decky/ui";
import { callable, definePlugin } from "@decky/api";
import { useEffect, useState } from "react";

type Running = { appid: number; name: string };
type Status = { code: string; seq: number; open: string[]; ip: string; host: string; port: number; listening: boolean };

const tick = callable<[running: Running[]], void>("tick");
const appInfo = callable<[appid: number, name: string, exe: string, launch: string, startDir: string], void>("app_info");
const needsInfo = callable<[ids: number[]], number[]>("needs_info");
const historyIds = callable<[], number[]>("history_ids");
const getStatus = callable<[], Status>("status");
const newCode = callable<[], string>("new_code");

const TICK_MS = 15000;

declare const SteamClient: any;
declare const SteamUIStore: any;
declare const appStore: any;

function running(): Running[] {
  const apps: any[] = (typeof SteamUIStore !== "undefined" && SteamUIStore?.RunningApps) || [];
  const list = apps.map((a) => ({ appid: Number(a.appid), name: String(a.display_name ?? "") }));
  // Older Steam builds: only the main running app.
  const main: any = (Router as any)?.MainRunningApp;
  if (list.length === 0 && main?.appid) {
    list.push({ appid: Number(main.appid), name: String(main.display_name ?? "") });
  }
  return list.filter((a) => a.appid > 0);
}

/** A shortcut's exe and launch options from Steam (null when it no longer exists). */
function details(appid: number): Promise<any | null> {
  return new Promise((resolve) => {
    let reg: { unregister: () => void } | null = null;
    const timer = setTimeout(() => {
      reg?.unregister();
      resolve(null);
    }, 1000);
    try {
      reg = SteamClient.Apps.RegisterForAppDetails(appid, (d: any) => {
        clearTimeout(timer);
        reg?.unregister();
        resolve(d);
      });
    } catch {
      clearTimeout(timer);
      resolve(null);
    }
  });
}

async function sendInfo(ids: number[]) {
  for (const id of await needsInfo(ids)) {
    const d = await details(id);
    if (!d) continue;
    const name = appStore?.GetAppOverviewByAppID?.(id)?.display_name ?? d.strDisplayName ?? "";
    await appInfo(id, name, d.strShortcutExe ?? "", d.strShortcutLaunchOptions ?? "", d.strShortcutStartDir ?? "");
  }
}

async function beat() {
  const list = running();
  await tick(list);
  await sendInfo(list.map((a) => a.appid));
}

function Content() {
  const [st, setSt] = useState<Status | null>(null);
  const load = () => getStatus().then(setSt).catch(() => setSt(null));
  useEffect(() => {
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, []);
  if (!st) return <PanelSection title="Gamut Recorder">Loading…</PanelSection>;
  return (
    <PanelSection title="Gamut Recorder">
      <PanelSectionRow>
        <Field label="Address" description={st.listening ? `Enter this in Gamut → Settings → Steam Deck (or ${st.host}.local)` : "Not reachable: the port is in use"}>
          {st.ip}:{st.port}
        </Field>
      </PanelSectionRow>
      <PanelSectionRow>
        <Field label="Pairing code">{st.code}</Field>
      </PanelSectionRow>
      <PanelSectionRow>
        <Field label="Sessions recorded">{st.seq}</Field>
      </PanelSectionRow>
      {st.open.length > 0 && (
        <PanelSectionRow>
          <Field label="Recording">{st.open.join(", ")}</Field>
        </PanelSectionRow>
      )}
      <PanelSectionRow>
        <ButtonItem layout="below" onClick={() => newCode().then(load)}>
          New pairing code
        </ButtonItem>
      </PanelSectionRow>
    </PanelSection>
  );
}

function Icon() {
  return (
    <svg width="1em" height="1em" viewBox="0 0 24 24" fill="currentColor">
      <path d="M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm1 5v4.6l3.7 2.2-.8 1.3L11 12V7h2Z" />
    </svg>
  );
}

export default definePlugin(() => {
  const timer = setInterval(() => beat().catch(() => {}), TICK_MS);
  beat().catch(() => {});
  // Exe and launch options of shortcuts in PlayTime's history, for matching in Gamut.
  historyIds().then(sendInfo).catch(() => {});
  return {
    name: "Gamut Recorder",
    titleView: <div className={staticClasses.Title}>Gamut Recorder</div>,
    content: <Content />,
    icon: <Icon />,
    onDismount() {
      clearInterval(timer);
    },
  };
});
