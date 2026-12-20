import { AuthProvider } from './AuthContext';
import { StudioHeader } from './StudioHeader';
import { ModelsProvider } from './ModelsContext';
import { CommandsProvider } from './CommandPalette';
import { SoundProvider } from './SoundProvider';

export default function StudiosLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="min-h-screen bg-canvas text-fg-soft font-sans antialiased selection:bg-accent-strong/30 selection:text-white">
      <AuthProvider>
        <SoundProvider>
          <ModelsProvider>
            <CommandsProvider>
              <StudioHeader />
              {children}
            </CommandsProvider>
          </ModelsProvider>
        </SoundProvider>
      </AuthProvider>
    </div>
  );
}
