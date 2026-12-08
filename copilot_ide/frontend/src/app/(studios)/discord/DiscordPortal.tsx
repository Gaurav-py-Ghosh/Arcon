"use client";

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { API_BASE, errorDetail, errorMessage } from '@/lib/api';

interface DiscordBridgeState {
  running: boolean;
  connected: boolean;
  bot_username: string;
  last_error: string;
}

interface DiscordStatusPayload {
  application_id: string;
  public_key: string;
  guild_id: string;
  channel_id: string;
  approver_ids: string;
  interactions_base_url: string;
  interactions_endpoint_url: string;
  gateway_bridge_enabled: boolean;
  bot_configured: boolean;
  webhook_configured: boolean;
  bot_token_masked: string;
  webhook_url_masked: string;
  invite_url: string;
  bridge: DiscordBridgeState;
  workspace_name?: string;
}

interface DiscordGuild {
  id: string;
  name: string;
}

interface DiscordChannel {
  id: string;
  name: string;
  type: number;
}

function inferAppIdFromToken(token: string): string {
  const clean = token.trim().replace(/^Bot\s+/i, '');
  const seg = clean.split('.')[0] || '';
  if (!seg || typeof atob !== 'function') return '';
  try {
    const b64 = seg.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4 - (seg.length % 4)) % 4);
    const decoded = atob(b64).trim();
    return /^\d{15,}$/.test(decoded) ? decoded : '';
  } catch {
    return '';
  }
}

function StepBadge({ step, done }: { step: number; done: boolean }) {
  return (
    <span
      className={`w-7 h-7 rounded-full flex items-center justify-center text-xs font-semibold flex-shrink-0 border ${
        done
          ? 'bg-success/15 border-success/40 text-success-fg'
          : 'bg-raised border-line-strong text-fg-soft'
      }`}
    >
      {done ? '✓' : step}
    </span>
  );
}

export function DiscordPortal() {
  const [mode, setMode] = useState<'bot' | 'webhook'>('bot');
  const [loading, setLoading] = useState(true);
  const [status, setStatus] = useState<DiscordStatusPayload | null>(null);

  const [botTokenInput, setBotTokenInput] = useState('');
  const [appId, setAppId] = useState('');
  const [publicKey, setPublicKey] = useState('');
  const [guildId, setGuildId] = useState('');
  const [channelId, setChannelId] = useState('');
  const [approverIds, setApproverIds] = useState('');
  const [webhookInput, setWebhookInput] = useState('');

  const [guilds, setGuilds] = useState<DiscordGuild[]>([]);
  const [channels, setChannels] = useState<DiscordChannel[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: 'ok' | 'err' | 'info'; text: string } | null>(null);

  const notifyHeader = useCallback((connected: boolean) => {
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('archon:discord-status', { detail: { connected } }));
    }
  }, []);

  const applyPayload = useCallback(
    (data: DiscordStatusPayload) => {
      setStatus(data);
      setAppId(data.application_id || '');
      setPublicKey(data.public_key || '');
      setGuildId(data.guild_id || '');
      setChannelId(data.channel_id || '');
      setApproverIds(data.approver_ids || '');
      notifyHeader(Boolean(data.bot_configured || data.webhook_configured));
    },
    [notifyHeader],
  );

  const fetchStatus = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetch(`${API_BASE}/api/platform/discord/status`);
      if (res.ok) {
        const data = (await res.json()) as DiscordStatusPayload;
        applyPayload(data);
        if (!data.bot_configured && data.webhook_configured) {
          setMode('webhook');
        }
      }
    } catch {
      // Backend offline — user can still inspect the portal
    } finally {
      setLoading(false);
    }
  }, [applyPayload]);

  useEffect(() => {
    void fetchStatus();
  }, [fetchStatus]);

  const effectiveAppId = useMemo(
    () => (appId.trim() || inferAppIdFromToken(botTokenInput) || '').trim(),
    [appId, botTokenInput],
  );

  const liveInviteUrl = useMemo(() => {
    if (!effectiveAppId) return '';
    let u = `https://discord.com/oauth2/authorize?client_id=${effectiveAppId}&permissions=2147551232&scope=bot%20applications.commands`;
    if (guildId.trim()) u += `&guild_id=${guildId.trim()}`;
    return u;
  }, [effectiveAppId, guildId]);

  const saveConfig = async (overrides?: Record<string, unknown>, okMsg = 'Saved Discord settings.') => {
    setBusy(true);
    setNotice(null);
    try {
      const res = await fetch(`${API_BASE}/api/platform/discord/config`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          application_id: effectiveAppId,
          public_key: publicKey.trim(),
          guild_id: guildId.trim(),
          channel_id: channelId.trim(),
          approver_ids: approverIds.trim(),
          ...(botTokenInput.trim() ? { bot_token: botTokenInput.trim() } : {}),
          ...(webhookInput.trim() ? { webhook_url: webhookInput.trim() } : {}),
          ...overrides,
        }),
      });
      const rawText = await res.text();
      if (!res.ok) {
        setNotice({ tone: 'err', text: errorDetail(rawText) });
        return null;
      }
      const data = JSON.parse(rawText) as DiscordStatusPayload;
      setBotTokenInput('');
      setWebhookInput('');
      applyPayload(data);
      if (okMsg) setNotice({ tone: 'ok', text: okMsg });
      return data;
    } catch (err) {
      setNotice({ tone: 'err', text: errorMessage(err) });
      return null;
    } finally {
      setBusy(false);
    }
  };

  const loadChannelsForGuild = async (gid: string) => {
    if (!gid.trim()) return;
    try {
      const res = await fetch(`${API_BASE}/api/platform/discord/guilds/${encodeURIComponent(gid.trim())}/channels`);
      if (res.ok) {
        const data = await res.json();
        setChannels(Array.isArray(data.channels) ? data.channels : []);
      }
    } catch {}
  };

  const handleLoadServers = async () => {
    setBusy(true);
    setNotice(null);
    try {
      if (botTokenInput.trim()) {
        const saved = await saveConfig({}, '');
        if (!saved) return;
      }
      const res = await fetch(`${API_BASE}/api/platform/discord/guilds`);
      const text = await res.text();
      if (!res.ok) {
        setNotice({ tone: 'err', text: errorDetail(text) });
        return;
      }
      const data = JSON.parse(text);
      const list = Array.isArray(data.guilds) ? (data.guilds as DiscordGuild[]) : [];
      setGuilds(list);
      if (data.application_id && !appId) {
        setAppId(String(data.application_id));
      }
      const chosenGuild = guildId || list[0]?.id || '';
      if (chosenGuild) {
        setGuildId(chosenGuild);
        await loadChannelsForGuild(chosenGuild);
      }
      setNotice({
        tone: list.length ? 'ok' : 'info',
        text: list.length
          ? `Found ${list.length} server(s) as @${data.bot?.username || 'archon-bot'}.`
          : 'Bot token is valid, but your bot has not joined a server yet. Click "Invite Bot to Discord Server" above.',
      });
    } catch (err) {
      setNotice({ tone: 'err', text: errorMessage(err) });
    } finally {
      setBusy(false);
    }
  };

  const handleSyncCommands = async () => {
    setBusy(true);
    setNotice(null);
    try {
      if (botTokenInput.trim() || guildId !== (status?.guild_id || '') || channelId !== (status?.channel_id || '')) {
        const saved = await saveConfig({}, '');
        if (!saved) return;
      }
      const res = await fetch(`${API_BASE}/api/platform/discord/sync-commands`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ guild_id: guildId.trim() || undefined }),
      });
      const text = await res.text();
      if (!res.ok) {
        setNotice({ tone: 'err', text: errorDetail(text) });
        return;
      }
      const data = JSON.parse(text);
      setNotice({
        tone: 'ok',
        text: `Synced ${data.count} slash command(s) (/ask, /audit, /change) to ${data.scope}.`,
      });
    } catch (err) {
      setNotice({ tone: 'err', text: errorMessage(err) });
    } finally {
      setBusy(false);
    }
  };

  const handleSendTest = async () => {
    setBusy(true);
    setNotice(null);
    try {
      if (
        botTokenInput.trim() ||
        webhookInput.trim() ||
        guildId !== (status?.guild_id || '') ||
        channelId !== (status?.channel_id || '')
      ) {
        const saved = await saveConfig({}, '');
        if (!saved) return;
      }
      const res = await fetch(`${API_BASE}/api/platform/discord/test`, { method: 'POST' });
      const text = await res.text();
      if (!res.ok) {
        setNotice({ tone: 'err', text: errorDetail(text) });
        return;
      }
      const data = JSON.parse(text);
      setNotice({ tone: 'ok', text: data.message || 'Sent test card to Discord.' });
    } catch (err) {
      setNotice({ tone: 'err', text: errorMessage(err) });
    } finally {
      setBusy(false);
    }
  };

  const handleToggleBridge = async (enabled: boolean) => {
    setBusy(true);
    setNotice(null);
    try {
      if (botTokenInput.trim()) {
        const saved = await saveConfig({ gateway_bridge_enabled: enabled }, '');
        if (!saved) return;
      }
      const res = await fetch(`${API_BASE}/api/platform/discord/bridge`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled }),
      });
      const text = await res.text();
      if (!res.ok) {
        setNotice({ tone: 'err', text: errorDetail(text) });
        return;
      }
      const data = JSON.parse(text) as DiscordStatusPayload;
      applyPayload(data);
      setNotice({
        tone: 'ok',
        text: enabled
          ? 'Local Gateway Bridge started. Slash commands now work from localhost without a tunnel.'
          : 'Local Gateway Bridge stopped.',
      });
    } catch (err) {
      setNotice({ tone: 'err', text: errorMessage(err) });
    } finally {
      setBusy(false);
    }
  };

  const handleClear = async (kind: 'bot' | 'webhook') => {
    setBusy(true);
    setNotice(null);
    try {
      const res = await fetch(`${API_BASE}/api/platform/discord/credentials?kind=${kind}`, { method: 'DELETE' });
      if (res.ok) {
        const data = (await res.json()) as DiscordStatusPayload;
        applyPayload(data);
        if (kind === 'bot') {
          setGuilds([]);
          setChannels([]);
        }
        setNotice({ tone: 'info', text: `Disconnected Discord ${kind}.` });
      }
    } finally {
      setBusy(false);
    }
  };

  const copyText = (txt: string, label: string) => {
    if (!txt) return;
    navigator.clipboard?.writeText(txt).then(
      () => setNotice({ tone: 'info', text: `Copied ${label} to clipboard.` }),
      () => {},
    );
  };

  const bridgeRunning = Boolean(status?.bridge?.running || status?.gateway_bridge_enabled);
  const bridgeConnected = Boolean(status?.bridge?.connected);
  const isConfigured = Boolean(status?.bot_configured || status?.webhook_configured);

  const statusBadge = bridgeConnected
    ? {
        dot: 'bg-success',
        pill: 'bg-success/10 border-success/30 text-success-fg',
        label: `Connected as @${status?.bridge?.bot_username || 'archon-bot'}`,
      }
    : status?.bot_configured
    ? {
        dot: 'bg-[#5865F2]',
        pill: 'bg-[#5865F2]/10 border-[#5865F2]/35 text-fg-soft',
        label: bridgeRunning ? 'Connecting to Discord…' : 'Bot Token Saved',
      }
    : status?.webhook_configured
    ? {
        dot: 'bg-success',
        pill: 'bg-success/10 border-success/30 text-success-fg',
        label: 'Channel Webhook Active',
      }
    : {
        dot: 'bg-fg-subtle',
        pill: 'bg-raised border-line text-fg-muted',
        label: loading ? 'Checking status…' : 'Not Connected',
      };

  const step1Done = Boolean(status?.bot_configured);
  const step2Done = Boolean(status?.bot_configured && (status?.guild_id || status?.channel_id));
  const step3Done = Boolean(bridgeConnected);

  return (
    <main className="min-h-[calc(100vh-56px)] bg-canvas text-fg">
      <div className="max-w-4xl mx-auto px-4 sm:px-6 py-8 space-y-6">
        {/* Top Live Status Header Card */}
        <section className="rounded-dialog border border-line bg-surface p-6 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-2.5">
              <span className="w-8 h-8 rounded-panel bg-[#5865F2]/15 border border-[#5865F2]/35 flex items-center justify-center text-[#8ea1ff]">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                  <path d="M20.317 4.37a19.791 19.791 0 0 0-4.885-1.515.074.074 0 0 0-.079.037c-.21.375-.444.864-.608 1.25a18.27 18.27 0 0 0-5.487 0 12.64 12.64 0 0 0-.617-1.25.077.077 0 0 0-.079-.037A19.736 19.736 0 0 0 3.677 4.37a.07.07 0 0 0-.032.027C.533 9.046-.32 13.58.099 18.057a.082.082 0 0 0 .031.057 19.9 19.9 0 0 0 5.993 3.03.078.078 0 0 0 .084-.028c.462-.63.874-1.295 1.226-1.994.021-.041.001-.09-.041-.106a13.107 13.107 0 0 1-1.872-.892.077.077 0 0 1-.008-.128 10.2 10.2 0 0 0 .372-.292.074.074 0 0 1 .077-.01c3.928 1.793 8.18 1.793 12.062 0a.074.074 0 0 1 .078.01c.12.098.246.198.373.292a.077.077 0 0 1-.006.127 12.299 12.299 0 0 1-1.873.892.077.077 0 0 0-.041.107c.36.698.772 1.362 1.225 1.993a.076.076 0 0 0 .084.028 19.839 19.839 0 0 0 6.002-3.03.077.077 0 0 0 .032-.054c.5-5.177-.838-9.674-3.549-13.66a.061.061 0 0 0-.031-.028z" />
                </svg>
              </span>
              <h1 className="text-xl font-semibold text-fg tracking-tight">Discord Integration</h1>
              <span className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border text-xs font-medium ${statusBadge.pill}`}>
                <span className={`w-1.5 h-1.5 rounded-full ${statusBadge.dot}`} />
                {statusBadge.label}
              </span>
            </div>
            <p className="text-sm text-fg-muted max-w-2xl">
              Invite an Archon bot to your Discord server to run <code className="font-mono text-fg-soft">/ask</code>,{' '}
              <code className="font-mono text-fg-soft">/audit</code>, and{' '}
              <code className="font-mono text-fg-soft">/change</code> directly from chat — or send audit alerts via a channel webhook.
            </p>
          </div>

          <div className="flex items-center gap-2 flex-shrink-0">
            {isConfigured && (
              <button
                type="button"
                disabled={busy}
                onClick={handleSendTest}
                className="px-3.5 py-2 rounded-control bg-raised hover:bg-selected border border-line text-sm font-medium text-success-fg cursor-pointer disabled:opacity-50"
              >
                Send Test Card
              </button>
            )}
            <Link
              href="/ide"
              className="px-3.5 py-2 rounded-control bg-canvas hover:bg-raised border border-line text-sm text-fg-muted hover:text-fg"
            >
              Back to Editor
            </Link>
          </div>
        </section>

        {notice && (
          <div
            role="status"
            className={`px-4 py-3 rounded-panel border text-sm flex items-center justify-between gap-3 ${
              notice.tone === 'err'
                ? 'bg-danger-soft border-danger/40 text-danger-fg'
                : notice.tone === 'ok'
                ? 'bg-success-soft border-success/40 text-success-fg'
                : 'bg-surface border-line text-fg-soft'
            }`}
          >
            <span>{notice.text}</span>
            <button
              type="button"
              onClick={() => setNotice(null)}
              className="text-xs opacity-70 hover:opacity-100 cursor-pointer"
            >
              Dismiss
            </button>
          </div>
        )}

        {/* 2-Card Mode Switcher */}
        <section className="grid grid-cols-1 sm:grid-cols-2 gap-3" aria-label="Discord setup mode">
          <button
            type="button"
            onClick={() => setMode('bot')}
            className={`text-left p-4 rounded-panel border transition-colors cursor-pointer space-y-1 ${
              mode === 'bot'
                ? 'bg-surface border-[#5865F2]/60 shadow-sm'
                : 'bg-surface/50 border-line hover:border-line-strong'
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-semibold text-fg">Interactive Bot</span>
              <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-[#5865F2]/15 text-[#9eb0ff] border border-[#5865F2]/30">
                Recommended
              </span>
            </div>
            <p className="text-xs text-fg-muted leading-relaxed">
              One-click server invite, slash commands (<code className="font-mono">/ask</code>,{' '}
              <code className="font-mono">/audit</code>, <code className="font-mono">/change</code>), and interactive approval cards. Works on localhost without a tunnel.
            </p>
          </button>

          <button
            type="button"
            onClick={() => setMode('webhook')}
            className={`text-left p-4 rounded-panel border transition-colors cursor-pointer space-y-1 ${
              mode === 'webhook'
                ? 'bg-surface border-[#5865F2]/60 shadow-sm'
                : 'bg-surface/50 border-line hover:border-line-strong'
            }`}
          >
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-semibold text-fg">Quick Channel Webhook</span>
              <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-raised text-fg-muted border border-line">
                30s Setup
              </span>
            </div>
            <p className="text-xs text-fg-muted leading-relaxed">
              Outbound notifications only — paste a Discord webhook URL to receive conformance reports and self-heal diffs in any channel.
            </p>
          </button>
        </section>

        {mode === 'bot' ? (
          <div className="space-y-4">
            {/* Step 1: Bot Token */}
            <section className="rounded-panel border border-line bg-surface p-5 space-y-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="flex items-start gap-3">
                  <StepBadge step={1} done={step1Done} />
                  <div>
                    <h2 className="text-base font-semibold text-fg">Connect your Bot Token</h2>
                    <p className="text-xs text-fg-muted mt-0.5">
                      Create an app in the Discord Developer Portal, open the <strong>Bot</strong> tab, and copy its token. Application ID is detected automatically.
                    </p>
                  </div>
                </div>
                <a
                  href="https://discord.com/developers/applications"
                  target="_blank"
                  rel="noreferrer"
                  className="text-xs font-medium text-accent-fg hover:underline flex-shrink-0"
                >
                  Open Developer Portal ↗
                </a>
              </div>

              <div className="pl-10 space-y-2.5">
                <div className="flex flex-col sm:flex-row gap-2">
                  <input
                    type="password"
                    aria-label="Discord Bot Token"
                    value={botTokenInput}
                    onChange={(e) => setBotTokenInput(e.target.value)}
                    placeholder={
                      status?.bot_configured
                        ? `Saved (${status.bot_token_masked}) — paste a new token to replace`
                        : 'Paste Bot Token from Discord Developer Portal'
                    }
                    className="flex-1 bg-canvas border border-line rounded-control px-3 py-2 text-sm font-mono text-fg focus:outline-none focus:border-accent placeholder-fg-subtle"
                  />
                  <button
                    type="button"
                    disabled={busy || (!botTokenInput.trim() && !status?.bot_configured)}
                    onClick={() => saveConfig(undefined, 'Saved Discord bot token.')}
                    className="px-4 py-2 rounded-control bg-accent-strong hover:bg-accent-hover text-white text-sm font-medium cursor-pointer disabled:opacity-50 flex-shrink-0"
                  >
                    Save Token
                  </button>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-fg-muted">
                  <div className="flex flex-wrap items-center gap-3">
                    {status?.bot_configured && (
                      <span className="text-success-fg">Token saved ({status.bot_token_masked})</span>
                    )}
                    {effectiveAppId && (
                      <span className="font-mono text-fg-subtle">App ID: {effectiveAppId}</span>
                    )}
                  </div>
                  {status?.bot_configured && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleClear('bot')}
                      className="text-danger-fg hover:underline cursor-pointer"
                    >
                      Disconnect Bot
                    </button>
                  )}
                </div>
              </div>
            </section>

            {/* Step 2: Invite Bot & Pick Server/Channel */}
            <section className="rounded-panel border border-line bg-surface p-5 space-y-4">
              <div className="flex items-start gap-3">
                <StepBadge step={2} done={step2Done} />
                <div>
                  <h2 className="text-base font-semibold text-fg">Invite Bot &amp; Pick a Channel</h2>
                  <p className="text-xs text-fg-muted mt-0.5">
                    Add your bot to any Discord server (zero privileged intents needed), then choose where Archon posts updates.
                  </p>
                </div>
              </div>

              <div className="pl-10 space-y-4">
                <div className="p-4 rounded-panel bg-[#5865F2]/10 border border-[#5865F2]/30 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                  <div className="space-y-0.5 min-w-0">
                    <div className="text-sm font-medium text-fg">One-click OAuth2 Server Invite</div>
                    <div className="text-xs text-fg-muted">
                      {liveInviteUrl
                        ? 'Opens Discord authorization with bot + slash command scopes.'
                        : 'Paste your Bot Token in Step 1 to unlock the invite link.'}
                    </div>
                  </div>
                  <div className="flex items-center gap-2 flex-shrink-0">
                    <button
                      type="button"
                      disabled={!liveInviteUrl}
                      onClick={() => copyText(liveInviteUrl, 'invite link')}
                      className="px-3 py-2 rounded-control bg-surface hover:bg-raised border border-line text-xs font-medium text-fg-soft disabled:opacity-40 cursor-pointer"
                    >
                      Copy Link
                    </button>
                    <button
                      type="button"
                      disabled={!liveInviteUrl}
                      onClick={() => liveInviteUrl && window.open(liveInviteUrl, '_blank', 'noopener,noreferrer')}
                      className="px-4 py-2 rounded-control bg-[#5865F2] hover:bg-[#4752c4] text-white text-xs font-semibold disabled:opacity-40 cursor-pointer"
                    >
                      Invite Bot to Discord Server ↗
                    </button>
                  </div>
                </div>

                <div className="space-y-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-medium text-fg-soft">Target Server &amp; Default Channel</span>
                    <button
                      type="button"
                      disabled={busy || (!status?.bot_configured && !botTokenInput.trim())}
                      onClick={handleLoadServers}
                      className="px-3 py-1.5 rounded-control bg-raised hover:bg-selected border border-line text-xs font-medium text-accent-fg cursor-pointer disabled:opacity-40"
                    >
                      Load Servers &amp; Channels
                    </button>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs text-fg-muted mb-1">Discord Server</label>
                      {guilds.length > 0 ? (
                        <select
                          aria-label="Discord Server"
                          value={guildId}
                          onChange={(e) => {
                            setGuildId(e.target.value);
                            void loadChannelsForGuild(e.target.value);
                          }}
                          className="w-full bg-canvas border border-line rounded-control px-3 py-2 text-sm text-fg focus:outline-none focus:border-accent"
                        >
                          <option value="">Select a server…</option>
                          {guilds.map((g) => (
                            <option key={g.id} value={g.id}>
                              {g.name}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <input
                          type="text"
                          value={guildId}
                          onChange={(e) => setGuildId(e.target.value)}
                          placeholder="Click Load Servers or paste Server ID"
                          className="w-full bg-canvas border border-line rounded-control px-3 py-2 text-sm font-mono text-fg focus:outline-none focus:border-accent placeholder-fg-subtle"
                        />
                      )}
                    </div>

                    <div>
                      <label className="block text-xs text-fg-muted mb-1">Default Channel</label>
                      {channels.length > 0 ? (
                        <select
                          aria-label="Discord Channel"
                          value={channelId}
                          onChange={(e) => setChannelId(e.target.value)}
                          className="w-full bg-canvas border border-line rounded-control px-3 py-2 text-sm text-fg focus:outline-none focus:border-accent"
                        >
                          <option value="">Select a #channel…</option>
                          {channels.map((c) => (
                            <option key={c.id} value={c.id}>
                              #{c.name}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <input
                          type="text"
                          value={channelId}
                          onChange={(e) => setChannelId(e.target.value)}
                          placeholder="Click Load Servers or paste Channel ID"
                          className="w-full bg-canvas border border-line rounded-control px-3 py-2 text-sm font-mono text-fg focus:outline-none focus:border-accent placeholder-fg-subtle"
                        />
                      )}
                    </div>
                  </div>
                </div>
              </div>
            </section>

            {/* Step 3: Activate & Sync */}
            <section className="rounded-panel border border-line bg-surface p-5 space-y-4">
              <div className="flex items-start gap-3">
                <StepBadge step={3} done={step3Done} />
                <div>
                  <h2 className="text-base font-semibold text-fg">Activate &amp; Sync Slash Commands</h2>
                  <p className="text-xs text-fg-muted mt-0.5">
                    Start the Local Gateway Bridge so Archon listens to Discord from your machine with no public URL or ngrok needed.
                  </p>
                </div>
              </div>

              <div className="pl-10 space-y-3">
                <div className="p-4 rounded-panel bg-canvas border border-line-subtle flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                  <div className="space-y-0.5">
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-medium text-fg">Local Gateway Bridge</span>
                      <span
                        className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                          bridgeConnected
                            ? 'bg-success/15 text-success-fg'
                            : bridgeRunning
                            ? 'bg-accent/15 text-accent-fg'
                            : 'bg-raised text-fg-muted'
                        }`}
                      >
                        {bridgeConnected ? 'Online' : bridgeRunning ? 'Connecting…' : 'Off'}
                      </span>
                    </div>
                    <p className="text-xs text-fg-muted">
                      Maintains an outbound WebSocket connection to Discord while Archon is running.
                    </p>
                    {status?.bridge?.last_error && (
                      <p className="text-xs text-danger-fg pt-1">Bridge note: {status.bridge.last_error}</p>
                    )}
                  </div>
                  <button
                    type="button"
                    disabled={busy || (!status?.bot_configured && !botTokenInput.trim())}
                    onClick={() => handleToggleBridge(!bridgeRunning)}
                    className={`px-4 py-2 rounded-control text-sm font-medium cursor-pointer disabled:opacity-40 flex-shrink-0 ${
                      bridgeRunning
                        ? 'bg-danger-soft text-danger-fg border border-danger/40 hover:bg-danger/20'
                        : 'bg-emerald-600 hover:bg-emerald-500 text-white'
                    }`}
                  >
                    {bridgeRunning ? 'Stop Bridge' : 'Start Bridge'}
                  </button>
                </div>

                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <button
                    type="button"
                    disabled={busy || (!status?.bot_configured && !botTokenInput.trim())}
                    onClick={handleSyncCommands}
                    className="px-4 py-2 rounded-control bg-accent-strong hover:bg-accent-hover text-white text-sm font-medium cursor-pointer disabled:opacity-40"
                  >
                    Sync Slash Commands
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => saveConfig(undefined, 'Saved server and channel preferences.')}
                    className="px-3.5 py-2 rounded-control bg-raised hover:bg-selected border border-line text-sm text-fg-soft cursor-pointer disabled:opacity-40"
                  >
                    Save Preferences
                  </button>
                  <button
                    type="button"
                    disabled={busy || (!status?.bot_configured && !botTokenInput.trim())}
                    onClick={handleSendTest}
                    className="px-3.5 py-2 rounded-control bg-canvas hover:bg-raised border border-line text-sm text-success-fg cursor-pointer disabled:opacity-40"
                  >
                    Send Test Card
                  </button>
                </div>
              </div>
            </section>

            {/* Collapsible Advanced & Cloud Hosting */}
            <details className="rounded-panel border border-line bg-surface">
              <summary className="px-5 py-3.5 text-sm font-medium text-fg-soft hover:text-fg cursor-pointer select-none">
                Advanced &amp; Cloud Hosting Options
              </summary>
              <div className="px-5 pb-5 pt-2 border-t border-line-subtle space-y-4">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div>
                    <label className="block text-xs text-fg-muted mb-1">Application ID Override</label>
                    <input
                      type="text"
                      value={effectiveAppId}
                      onChange={(e) => setAppId(e.target.value)}
                      placeholder="Auto-detected from Bot Token"
                      className="w-full bg-canvas border border-line rounded-control px-3 py-2 text-xs font-mono text-fg focus:outline-none focus:border-accent"
                    />
                  </div>
                  <div>
                    <label className="block text-xs text-fg-muted mb-1">Allowed Approver User IDs (CSV)</label>
                    <input
                      type="text"
                      value={approverIds}
                      onChange={(e) => setApproverIds(e.target.value)}
                      placeholder="Leave blank to allow server members"
                      className="w-full bg-canvas border border-line rounded-control px-3 py-2 text-xs font-mono text-fg focus:outline-none focus:border-accent"
                    />
                  </div>
                </div>

                <div className="space-y-2 pt-2 border-t border-line-subtle">
                  <div className="text-xs font-medium text-fg-soft">Public HTTP Interactions Webhook (Cloud Deployments)</div>
                  <p className="text-xs text-fg-muted">
                    Only needed if you host Archon on a public HTTPS URL instead of using the Local Gateway Bridge.
                  </p>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs text-fg-muted mb-1">Ed25519 Public Key</label>
                      <input
                        type="text"
                        value={publicKey}
                        onChange={(e) => setPublicKey(e.target.value)}
                        placeholder="Hex key from Discord General Information"
                        className="w-full bg-canvas border border-line rounded-control px-3 py-1.5 text-xs font-mono text-fg focus:outline-none focus:border-accent"
                      />
                    </div>
                    <div>
                      <label className="block text-xs text-fg-muted mb-1">Interactions Endpoint URL</label>
                      <div className="flex items-center gap-2">
                        <code className="flex-1 bg-canvas border border-line rounded-control px-2.5 py-1.5 text-xs font-mono text-fg-soft truncate">
                          {status?.interactions_endpoint_url || `${API_BASE}/api/ci/approvals/discord/interactions`}
                        </code>
                        <button
                          type="button"
                          onClick={() =>
                            copyText(
                              status?.interactions_endpoint_url || `${API_BASE}/api/ci/approvals/discord/interactions`,
                              'endpoint URL',
                            )
                          }
                          className="px-2.5 py-1.5 rounded-control bg-raised border border-line text-xs text-fg-soft cursor-pointer"
                        >
                          Copy
                        </button>
                      </div>
                    </div>
                  </div>
                  <div className="pt-1">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => saveConfig(undefined, 'Saved advanced Discord settings.')}
                      className="px-3.5 py-1.5 rounded-control bg-raised hover:bg-selected border border-line text-xs font-medium text-fg cursor-pointer disabled:opacity-40"
                    >
                      Save Advanced Settings
                    </button>
                  </div>
                </div>
              </div>
            </details>
          </div>
        ) : (
          /* Quick Channel Webhook Mode */
          <section className="rounded-panel border border-line bg-surface p-6 space-y-4">
            <div>
              <h2 className="text-base font-semibold text-fg">Connect a Channel Webhook</h2>
              <p className="text-xs text-fg-muted mt-1 leading-relaxed">
                In Discord, open <strong>Channel Settings → Integrations → Webhooks → New Webhook</strong>, copy the URL, and paste it below.
              </p>
            </div>

            <div className="flex flex-col sm:flex-row gap-2">
              <input
                type="password"
                aria-label="Discord Webhook URL"
                value={webhookInput}
                onChange={(e) => setWebhookInput(e.target.value)}
                placeholder={
                  status?.webhook_configured
                    ? `Saved (${status.webhook_url_masked}) — paste a new URL to replace`
                    : 'https://discord.com/api/webhooks/...'
                }
                className="flex-1 bg-canvas border border-line rounded-control px-3 py-2 text-sm font-mono text-fg focus:outline-none focus:border-accent placeholder-fg-subtle"
              />
              <button
                type="button"
                disabled={busy || (!webhookInput.trim() && !status?.webhook_configured)}
                onClick={() => saveConfig(undefined, 'Saved Discord webhook.')}
                className="px-4 py-2 rounded-control bg-accent-strong hover:bg-accent-hover text-white text-sm font-medium cursor-pointer disabled:opacity-50 flex-shrink-0"
              >
                Save Webhook
              </button>
              <button
                type="button"
                disabled={busy || (!webhookInput.trim() && !status?.webhook_configured)}
                onClick={handleSendTest}
                className="px-3.5 py-2 rounded-control bg-raised hover:bg-selected border border-line text-sm text-success-fg cursor-pointer disabled:opacity-40 flex-shrink-0"
              >
                Send Test
              </button>
            </div>

            {status?.webhook_configured && (
              <div className="flex items-center justify-between text-xs text-fg-muted pt-1">
                <span className="text-success-fg">Webhook saved ({status.webhook_url_masked})</span>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => handleClear('webhook')}
                  className="text-danger-fg hover:underline cursor-pointer"
                >
                  Remove Webhook
                </button>
              </div>
            )}
          </section>
        )}

        {/* Compact Slash Commands Reference */}
        <section className="rounded-panel border border-line-subtle bg-surface/60 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-xs">
          <span className="font-medium text-fg-soft">Available Discord Commands</span>
          <div className="flex flex-wrap items-center gap-2 font-mono">
            <span className="px-2.5 py-1 rounded-control bg-canvas border border-line text-fg-muted">
              <strong className="text-fg">/ask</strong> query the codebase
            </span>
            <span className="px-2.5 py-1 rounded-control bg-canvas border border-line text-fg-muted">
              <strong className="text-fg">/audit</strong> run conformance check
            </span>
            <span className="px-2.5 py-1 rounded-control bg-canvas border border-line text-fg-muted">
              <strong className="text-fg">/change</strong> request a guarded edit
            </span>
          </div>
        </section>
      </div>
    </main>
  );
}
