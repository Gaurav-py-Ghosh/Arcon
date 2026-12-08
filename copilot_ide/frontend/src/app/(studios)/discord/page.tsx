import type { Metadata } from 'next';
import { DiscordPortal } from './DiscordPortal';

export const metadata: Metadata = {
  title: 'Discord · Archon Copilot',
};

export default function DiscordPage() {
  return <DiscordPortal />;
}
