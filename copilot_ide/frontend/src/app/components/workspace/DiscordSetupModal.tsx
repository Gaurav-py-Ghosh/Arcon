"use client";

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Dialog } from '../ui/Dialog';
import { Icons } from '../ui/Icons';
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

export function DiscordSetupModal({
  isOpen,
  onClose,
  onStatusChange,
}: {
  isOpen: boolean;
  onClose: () => void;
  onStatusChange?: (connected: boolean) => void;
}) {
  const [tab, setTab] = useState<'bot' | 'webhook'>('bot');
  const [loading, setLoading] = useState(false);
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

  const applyPayload = useCallback(
    (data: DiscordStatusPayload) => {
      setStatus(data);
      setAppId(data.application_id || '');
      setPublicKey(data.public_key || '');
      setGuildId(data.guild_id || '');
      setChannelId(data.channel_id || '');
      setApproverIds(data.approver_ids || '');
      if (onStatusChange) {
        onStatusChange(Boolean(data.bot_configured || data.webhook_configured));
      }
    },
    [onStatusChange],
  );

  const fetchStatus = useCallback(async () => {
    setLoading(true);
    try {
      const res = await fetch(`${API_BASE}/api/platform/discord/status`);
      if (res.ok) {
        const data = (await res.json()) as DiscordStatusPayload;
        applyPayload(data);
      }
    } catch {
      // ignore offline
    } finally {
      setLoading(false);
    }
  }, [applyPayload]);

  useEffect(() => {
    if (isOpen) {
      setNotice(null);
      setBotTokenInput('');
      setWebhookInput('');
      void fetchStatus();
    }
  }, [isOpen, fetchStatus]);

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

  const saveConfig = async (overrides?: Record<string, unknown>, okMsg = 'Saved Discord configuration.') => {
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
      setNotice({ tone: 'ok', text: okMsg });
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
        const saved = await saveConfig({}, 'Verified bot token & loaded servers.');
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
          : 'Bot token is valid, but the bot is not in any server yet. Click "Invite Bot to Discord Server" above!',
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
      if (botTokenInput.trim() || guildId !== (status?.guild_id || '')) {
        const saved = await saveConfig({}, 'Saved config before syncing commands.');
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
      if (botTokenInput.trim() || webhookInput.trim() || channelId !== (status?.channel_id || '')) {
        const saved = await saveConfig({}, 'Saved config...');
        if (!saved) return;
      }
      const res = await fetch(`${API_BASE}/api/platform/discord/test`, { method: 'POST' });
      const text = await res.text();
      if (!res.ok) {
        setNotice({ tone: 'err', text: errorDetail(text) });
        return;
      }
      const data = JSON.parse(text);
      setNotice({ tone: 'ok', text: data.message || 'Sent test message to Discord!' });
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
          ? 'Local Gateway Bridge started — `/ask`, `/audit` & `/change` work without a public URL!'
          : 'Stopped Local Gateway Bridge.',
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
        setNotice({ tone: 'info', text: `Cleared ${kind} credentials.` });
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

  if (!isOpen) return null;

  const bridgeRunning = Boolean(status?.bridge?.running || status?.gateway_bridge_enabled);
  const bridgeConnected = Boolean(status?.bridge?.connected);

  return (
    <Dialog
      onClose={onClose}
      label="Connect Discord Bot & Channel"
      className="flex items-center justify-center p-4"
      backdrop="backdrop:bg-black/80 backdrop:backdrop-blur-xs"
    >
      <div
        className="bg-surface border border-line rounded-dialog max-w-[640px] w-full shadow-raised overflow-hidden flex flex-col max-h-[90vh]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="p-4 border-b border-line-subtle bg-canvas flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <span className="w-2.5 h-2.5 rounded-full bg-[#5865F2]" />
            <div>
              <h3 className="text-base font-mono font-bold text-fg">
                Discord Bot Invite & Channel Setup
              </h3>
              <p className="text-xs font-mono text-fg-muted">
                Connect Archon (`/ask`, `/audit`, `/change`, approval gates) to your Discord server
              </p>
            </div>
          </div>
          <button
            aria-label="Close"
            onClick={onClose}
            className="text-fg-subtle hover:text-fg-soft p-1 cursor-pointer"
          >
            <Icons.Close />
          </button>
        </div>

        {/* Mode Switch Tabs */}
        <div className="flex border-b border-line-subtle bg-canvas px-4 text-xs font-mono">
          <button
            type="button"
            onClick={() => setTab('bot')}
            className={`px-3 py-2 border-b-2 cursor-pointer transition-colors ${
              tab === 'bot' ? 'border-[#5865F2] text-fg font-semibold' : 'border-transparent text-fg-subtle hover:text-fg'
            }`}
          >
            Interactive Bot &amp; Invite (Slash Commands)
          </button>
          <button
            type="button"
            onClick={() => setTab('webhook')}
            className={`px-3 py-2 border-b-2 cursor-pointer transition-colors ${
              tab === 'webhook' ? 'border-[#5865F2] text-fg font-semibold' : 'border-transparent text-fg-subtle hover:text-fg'
            }`}
          >
            Quick Channel Webhook (Notifications Only)
          </button>
        </div>

        <div className="p-4 overflow-y-auto space-y-4 custom-scrollbar text-xs font-mono">
          {loading && !status && (
            <div className="text-fg-subtle">Loading Discord configuration...</div>
          )}

          {notice && (
            <div
              className={`p-2.5 rounded-control border ${
                notice.tone === 'err'
                  ? 'bg-danger-soft border-danger/40 text-danger-fg'
                  : notice.tone === 'ok'
                  ? 'bg-success-soft border-success/40 text-success-fg'
                  : 'bg-raised border-line text-fg-soft'
              }`}
            >
              {notice.text}
            </div>
          )}

          {tab === 'bot' ? (
            <>
              {/* Quick Developer Portal Guide */}
              <div className="p-3 rounded-control bg-canvas border border-line-subtle space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-fg">How to create &amp; invite your Discord bot (1 minute):</span>
                  <a
                    href="https://discord.com/developers/applications"
                    target="_blank"
                    rel="noreferrer"
                    className="text-accent-fg hover:underline"
                  >
                    Open Developer Portal ↗
                  </a>
                </div>
                <ol className="list-decimal list-inside space-y-0.5 text-fg-muted">
                  <li>Click <strong>New Application</strong> in Discord Developer Portal &rarr; <strong>Bot</strong> tab &rarr; copy <strong>Token</strong>.</li>
                  <li>Paste Bot Token below (Application ID auto-fills), then click <strong>Invite Bot to Discord Server</strong>.</li>
                  <li>Pick your server &amp; channel, enable <strong>Local Gateway Bridge</strong> (works on localhost without a tunnel!), and click <strong>Sync Slash Commands</strong>.</li>
                </ol>
              </div>

              {/* Bot Token & App ID */}
              <div className="space-y-3">
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label className="text-fg-soft font-semibold">Discord Bot Token</label>
                    {status?.bot_configured && (
                      <div className="flex items-center gap-2">
                        <span className="text-success-fg">Saved: {status.bot_token_masked}</span>
                        <button
                          type="button"
                          onClick={() => handleClear('bot')}
                          className="text-danger-fg hover:underline cursor-pointer"
                        >
                          Clear
                        </button>
                      </div>
                    )}
                  </div>
                  <input
                    type="password"
                    value={botTokenInput}
                    onChange={(e) => setBotTokenInput(e.target.value)}
                    placeholder={status?.bot_configured ? 'Paste new Bot Token to replace existing' : 'Paste Bot Token from Discord -> Bot -> Reset Token'}
                    className="w-full bg-canvas border border-line rounded-control px-3 py-2 text-fg focus:outline-none focus:border-accent"
                  />
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-fg-muted mb-1">Application ID (auto-detected from token)</label>
                    <input
                      type="text"
                      value={effectiveAppId}
                      onChange={(e) => setAppId(e.target.value)}
                      placeholder="e.g. 123456789012345678"
                      className="w-full bg-canvas border border-line rounded-control px-3 py-1.5 text-fg focus:outline-none focus:border-accent"
                    />
                  </div>
                  <div>
                    <label className="block text-fg-muted mb-1">Allowed Discord User IDs (optional CSV)</label>
                    <input
                      type="text"
                      value={approverIds}
                      onChange={(e) => setApproverIds(e.target.value)}
                      placeholder="Leave blank to allow server members"
                      className="w-full bg-canvas border border-line rounded-control px-3 py-1.5 text-fg focus:outline-none focus:border-accent"
                    />
                  </div>
                </div>
              </div>

              {/* OAuth2 Invite Banner */}
              <div className="p-3 rounded-control bg-[#5865F2]/10 border border-[#5865F2]/40 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="font-semibold text-fg">Invite Bot to Any Discord Server</div>
                    <div className="text-[11px] text-fg-muted">
                      Grants `bot` + `applications.commands` scopes (zero privileged intents required).
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={!liveInviteUrl}
                      onClick={() => copyText(liveInviteUrl, 'OAuth2 invite URL')}
                      className="px-2.5 py-1.5 rounded-control bg-surface hover:bg-raised border border-line text-fg-soft disabled:opacity-50 cursor-pointer"
                    >
                      Copy Link
                    </button>
                    <button
                      type="button"
                      disabled={!liveInviteUrl}
                      onClick={() => liveInviteUrl && window.open(liveInviteUrl, '_blank', 'noopener,noreferrer')}
                      className="px-3 py-1.5 rounded-control bg-[#5865F2] hover:bg-[#4752c4] text-white font-semibold disabled:opacity-50 cursor-pointer"
                    >
                      Invite Bot to Discord Server ↗
                    </button>
                  </div>
                </div>
                {liveInviteUrl && (
                  <div className="text-[11px] text-fg-subtle truncate" title={liveInviteUrl}>
                    {liveInviteUrl}
                  </div>
                )}
              </div>

              {/* Guild & Channel Selector */}
              <div className="p-3 rounded-control bg-canvas border border-line-subtle space-y-2.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-fg">Target Server &amp; Channel</span>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={handleLoadServers}
                    className="px-2.5 py-1 rounded-control bg-raised hover:bg-overlay border border-line text-accent-fg cursor-pointer disabled:opacity-50"
                  >
                    Load Servers &amp; Channels
                  </button>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <div>
                    <label className="block text-fg-muted mb-1">Server (Guild)</label>
                    {guilds.length > 0 ? (
                      <select
                        aria-label="Discord Server"
                        value={guildId}
                        onChange={(e) => {
                          setGuildId(e.target.value);
                          void loadChannelsForGuild(e.target.value);
                        }}
                        className="w-full bg-surface border border-line rounded-control px-2.5 py-1.5 text-fg"
                      >
                        <option value="">-- Select server --</option>
                        {guilds.map((g) => (
                          <option key={g.id} value={g.id}>
                            {g.name} ({g.id})
                          </option>
                        ))}
                      </select>
                    ) : (
                      <input
                        type="text"
                        value={guildId}
                        onChange={(e) => setGuildId(e.target.value)}
                        placeholder="Guild ID (for instant slash commands)"
                        className="w-full bg-surface border border-line rounded-control px-2.5 py-1.5 text-fg"
                      />
                    )}
                  </div>
                  <div>
                    <label className="block text-fg-muted mb-1">Default Channel</label>
                    {channels.length > 0 ? (
                      <select
                        aria-label="Discord Channel"
                        value={channelId}
                        onChange={(e) => setChannelId(e.target.value)}
                        className="w-full bg-surface border border-line rounded-control px-2.5 py-1.5 text-fg"
                      >
                        <option value="">-- Select #channel --</option>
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
                        placeholder="Channel ID (for CI & Test cards)"
                        className="w-full bg-surface border border-line rounded-control px-2.5 py-1.5 text-fg"
                      />
                    )}
                  </div>
                </div>
              </div>

              {/* Connection Mode: Local Gateway Bridge vs Public HTTP Endpoint */}
              <div className="p-3 rounded-control bg-canvas border border-line-subtle space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="font-semibold text-fg flex items-center gap-2">
                      <span>Local Gateway Bridge (No Public Tunnel Needed)</span>
                      <span
                        className={`px-1.5 py-0.5 rounded text-[10px] ${
                          bridgeConnected
                            ? 'bg-success-soft text-success-fg'
                            : bridgeRunning
                            ? 'bg-accent/20 text-accent-fg'
                            : 'bg-raised text-fg-muted'
                        }`}
                      >
                        {bridgeConnected
                          ? `Connected${status?.bridge?.bot_username ? ` (@${status.bridge.bot_username})` : ''}`
                          : bridgeRunning
                          ? 'Connecting...'
                          : 'Off'}
                      </span>
                    </div>
                    <div className="text-[11px] text-fg-muted">
                      Connects outbound from your laptop to Discord Gateway so `/ask`, `/audit` &amp; `/change` work on localhost.
                    </div>
                  </div>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleToggleBridge(!bridgeRunning)}
                    className={`px-3 py-1.5 rounded-control font-semibold cursor-pointer disabled:opacity-50 ${
                      bridgeRunning
                        ? 'bg-danger-soft text-danger-fg border border-danger/40 hover:bg-danger/20'
                        : 'bg-emerald-600 hover:bg-emerald-500 text-white'
                    }`}
                  >
                    {bridgeRunning ? 'Stop Bridge' : 'Start Local Bridge'}
                  </button>
                </div>

                {status?.bridge?.last_error && (
                  <div className="text-[11px] text-danger-fg">Bridge note: {status.bridge.last_error}</div>
                )}

                <details className="pt-1 border-t border-line-subtle">
                  <summary className="cursor-pointer text-fg-muted hover:text-fg">
                    Optional: Cloud / Public HTTP Interactions Webhook Mode (requires Public Key &amp; HTTPS URL)
                  </summary>
                  <div className="mt-2 space-y-2">
                    <div>
                      <label className="block text-fg-muted mb-1">Discord Ed25519 Public Key</label>
                      <input
                        type="text"
                        value={publicKey}
                        onChange={(e) => setPublicKey(e.target.value)}
                        placeholder="Hex public key from Discord General Information"
                        className="w-full bg-surface border border-line rounded-control px-2.5 py-1.5 text-fg"
                      />
                    </div>
                    <div className="flex items-center gap-2">
                      <code className="flex-1 bg-surface border border-line rounded-control px-2.5 py-1.5 text-fg-soft truncate">
                        {status?.interactions_endpoint_url || `${API_BASE}/api/ci/approvals/discord/interactions`}
                      </code>
                      <button
                        type="button"
                        onClick={() =>
                          copyText(
                            status?.interactions_endpoint_url || `${API_BASE}/api/ci/approvals/discord/interactions`,
                            'Interactions Endpoint URL',
                          )
                        }
                        className="px-2.5 py-1.5 rounded-control bg-raised border border-line text-fg-soft cursor-pointer"
                      >
                        Copy URL
                      </button>
                    </div>
                  </div>
                </details>
              </div>
            </>
          ) : (
            <div className="space-y-3">
              <div className="p-3 rounded-control bg-canvas border border-line-subtle space-y-1 text-fg-muted">
                <div className="font-semibold text-fg">Fastest 30-second setup (outbound embeds only):</div>
                <p>
                  In Discord: open <strong>Channel Settings &rarr; Integrations &rarr; Webhooks &rarr; New Webhook &rarr; Copy Webhook URL</strong>.
                  Archon will post audit results, self-heal diffs, and status alerts straight to that channel.
                </p>
              </div>
              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="text-fg-soft font-semibold">Discord Webhook URL</label>
                  {status?.webhook_configured && (
                    <div className="flex items-center gap-2">
                      <span className="text-success-fg">Saved: {status.webhook_url_masked}</span>
                      <button
                        type="button"
                        onClick={() => handleClear('webhook')}
                        className="text-danger-fg hover:underline cursor-pointer"
                      >
                        Clear
                      </button>
                    </div>
                  )}
                </div>
                <input
                  type="password"
                  value={webhookInput}
                  onChange={(e) => setWebhookInput(e.target.value)}
                  placeholder="https://discord.com/api/webhooks/..."
                  className="w-full bg-canvas border border-line rounded-control px-3 py-2 text-fg focus:outline-none focus:border-accent"
                />
              </div>
            </div>
          )}
        </div>

        {/* Footer Actions */}
        <div className="p-4 border-t border-line-subtle bg-canvas flex flex-wrap items-center justify-between gap-2 text-xs font-mono">
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => saveConfig(undefined, 'Saved Discord settings.')}
              className="px-3.5 py-1.5 rounded-control bg-accent-strong hover:bg-accent-hover text-white font-semibold cursor-pointer disabled:opacity-50"
            >
              {tab === 'webhook' ? 'Save Webhook' : 'Save Bot Config'}
            </button>
            {tab === 'bot' && (
              <button
                type="button"
                disabled={busy}
                onClick={handleSyncCommands}
                className="px-3 py-1.5 rounded-control bg-raised hover:bg-overlay border border-line text-fg cursor-pointer disabled:opacity-50"
              >
                Sync Slash Commands
              </button>
            )}
            <button
              type="button"
              disabled={busy}
              onClick={handleSendTest}
              className="px-3 py-1.5 rounded-control bg-raised hover:bg-overlay border border-line text-success-fg cursor-pointer disabled:opacity-50"
            >
              Send Test Card
            </button>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="px-3 py-1.5 rounded-control bg-surface hover:bg-raised border border-line text-fg-muted cursor-pointer"
          >
            Close
          </button>
        </div>
      </div>
    </Dialog>
  );
}
