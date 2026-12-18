import type { Metadata } from 'next';
import { ArchonHome } from './ArchonHome';

export const metadata: Metadata = {
  title: 'Archon',
  description: 'Interactive architecture sanctuary and slash command router.',
};

export default function HomePage() {
  return <ArchonHome />;
}
