"use client";
import { useEffect, useRef } from 'react';
import { readLastProject, writeLastProject } from './lastProject';
import { useFeedback } from '../../components/ui/Feedback';
import { errorDetail } from '@/lib/api';
import { normalizeProjectKey, mergeRecentProjectPaths } from '@/lib/memory';
import { useAuth } from '../AuthContext';
import type { IdeProps } from './IdeContext';
import type { IdeStore } from './useIdeStore';
import type { ApiKeysApi } from './useApiKeys';
import type { EditorApi } from './useEditorActions';
import { mapSessionMarkers, sessionMatchesProject } from './violationUtils';

/* -- Workspace: open project, recent list, file tree, create/rename/delete, quick-open file list - */
export function useProjectActions(ide: IdeProps & IdeStore & ApiKeysApi & EditorApi) {
  const { toast, confirmDialog } = useFeedback();
  const { user, memory, recentProjects: userRecentProjects, recordProjectOpen, saveTabsForProject } = useAuth();
  const tabsRestoredRef = useRef<string>('');
  const {
    activeTabPath,
    apiBase,
    currentProjectPath,
    fetchApiKeyStatus,
    githubRepoInfo,
    handleOpenFile,
    inlineCreateName,
    inlineCreateState,
    isGitHubWorkspace,
    openTabs,
    quickOpenInputRef,
    renameTarget,
    renameValue,
    setActiveTabPath,
    setAllFiles,
    setCurrentProjectName,
    setCurrentProjectPath,
    setEditorContent,
    editorStates,
    setGitBranch,
    setInlineCreateName,
    setInlineCreateState,
    setKnowledgeGraphData,
    setLoadingTree,
    setOpenTabs,
    setQuickOpenIndex,
    setQuickOpenQuery,
    setRecentProjects,
    setRenameTarget,
    setRenameValue,
    setWorkspaceError,
    setShowOpenProjectModal,
    setTerminals,
    setWorkspaceTree,
    showQuickOpen,
    setGithubRepoInfo,
    setIsGitHubWorkspace,
    setViolationMarkers,
  } = ide;

  // Open Any Custom Folder / Project (with create_if_missing)
  // quiet: used when reopening a remembered folder on load; a failure just forgets it
  const serviceDown = `The orchestrator service (${apiBase}) isn't responding. Start it with: docker compose up -d orchestrator-service`;

  const syncSessionMarkers = async (projectPath: string) => {
    try {
      const confRes = await fetch(`${apiBase}/api/conformance/session`);
      if (confRes.ok) {
        const confData = await confRes.json();
        if (confData?.session && sessionMatchesProject(confData.session.targetPath, projectPath)) {
          setViolationMarkers(mapSessionMarkers(confData.session));
          return;
        }
      }
    } catch {}
    setViolationMarkers([]);
  };

  const restoreProjectTabs = async (projectKey: string, fallbackReadme: boolean) => {
    const savedRecord = userRecentProjects.find(r => r.project_key === projectKey);
    const savedTabs = (savedRecord?.open_tabs || []).filter(p => p && !p.startsWith('local://'));
    if (savedTabs.length > 0) {
      const opened: string[] = [];
      for (const tabPath of savedTabs.slice(0, 12)) {
        const res = await handleOpenFile(tabPath);
        if (res) opened.push(res);
      }
      const preferredActive = savedRecord?.active_tab_path;
      if (preferredActive && opened.includes(preferredActive)) {
        await handleOpenFile(preferredActive);
      }
      tabsRestoredRef.current = projectKey;
      return;
    }

    tabsRestoredRef.current = projectKey;
    if (fallbackReadme) {
      setTimeout(async () => {
        try {
          const readmeRes = await fetch(`${apiBase}/api/workspace/file?path=README.md`);
          if (readmeRes.ok) {
            const fileData = await readmeRes.json();
            const newTab = {
              path: fileData.path,
              name: fileData.filename,
              content: fileData.content,
              original: fileData.content
            };
            setOpenTabs([newTab]);
            setActiveTabPath(fileData.path);
            setEditorContent(fileData.content);
          }
        } catch (err) {}
      }, 150);
    }
  };

  const handleOpenProject = async (targetPath: string, shouldCreate: boolean = false, { quiet = false, openReadme = true } = {}) => {
    if (!targetPath.trim()) return;
    try {
      const res = await fetch(`${apiBase}/api/workspace/open-project`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: targetPath.trim(), create_if_missing: shouldCreate })
      });
      if (res.ok) {
        const data = await res.json();
        setCurrentProjectName(data.current_project);
        setCurrentProjectPath(data.project_path);
        setGitBranch(data.git_branch || 'main');
        setRecentProjects(mergeRecentProjectPaths(userRecentProjects, data.recent_projects || []));
        let projectKind: 'local' | 'github' = 'local';
        let ghFullName: string | null = null;
        if (!data.project_path?.includes('test_codebases/imported')) {
          setIsGitHubWorkspace(false);
          setGithubRepoInfo(null);
        } else {
          projectKind = 'github';
          setIsGitHubWorkspace(true);
          const parts = (data.current_project || '').split('__');
          if (parts.length === 2) {
            ghFullName = `${parts[0]}/${parts[1]}`;
            setGithubRepoInfo({
              owner: parts[0],
              repo: parts[1],
              full_name: ghFullName,
              default_branch: data.git_branch || 'main',
              can_push: false,
              is_fork: false,
              stars: 0
            });
          }
        }
        setShowOpenProjectModal(false);
        setOpenTabs([]);
        setActiveTabPath('');
        setEditorContent('');
        editorStates.current.clear();
        tabsRestoredRef.current = '';
        setTerminals(prev => prev.map(t => ({ ...t, cwd: data.project_path })));

        const projectKey = normalizeProjectKey(data.project_path, ghFullName);
        if (user) {
          void recordProjectOpen({
            project_key: projectKey,
            project_path: data.project_path,
            project_name: data.current_project,
            kind: projectKind,
            git_branch: data.git_branch || 'main',
            set_as_last: true,
          });
        }
        
        // Refresh File Explorer Tree immediately
        const treeRes = await fetch(`${apiBase}/api/workspace/tree`);
        if (treeRes.ok) {
          const treeData = await treeRes.json();
          setWorkspaceTree(treeData.tree || []);
        }
        await syncSessionMarkers(data.project_path);

        // Restore saved tabs for this project, falling back to README.md
        await restoreProjectTabs(projectKey, openReadme);
      } else {
        const detail = errorDetail(await res.text());
        if (!quiet) toast({
          tone: 'error',
          title: `Couldn't open ${targetPath.trim()}`,
          detail: `${detail} Check the path, or pick a recent project.`,
        });
      }
    } catch {
      if (!quiet) toast({
        tone: 'error',
        title: `Couldn't open ${targetPath.trim()}`,
        detail: serviceDown,
        action: { label: 'Retry', run: () => handleOpenProject(targetPath, shouldCreate) },
      });
    }
  };

  // Upload a local folder picked from the browser onto the hosted server (for cloud deployments)
  const handleUploadLocalFolder = async (files: FileList): Promise<boolean> => {
    const fileList = Array.from(files || []);
    if (fileList.length === 0) return false;

    const firstRel = (fileList[0] as File & { webkitRelativePath?: string }).webkitRelativePath || fileList[0].name;
    const folderName = firstRel.split('/')[0] || 'uploaded_project';

    const skipDirs = new Set([
      'node_modules', '.git', '.venv', 'venv', '__pycache__',
      '.next', 'out', 'dist', 'build', '.pytest_cache', 'coverage',
    ]);
    const binaryExts = new Set([
      '.png', '.jpg', '.jpeg', '.gif', '.webp', '.ico', '.pdf', '.zip', '.tar', '.gz',
      '.woff', '.woff2', '.ttf', '.eot', '.mp4', '.mp3', '.wav', '.exe', '.dll',
      '.so', '.dylib', '.pyc', '.class', '.jar', '.db', '.sqlite', '.sqlite3', '.bin',
    ]);
    const maxFiles = 400;
    const maxFileBytes = 512 * 1024;
    const maxTotalBytes = 15 * 1024 * 1024;

    let totalBytes = 0;
    const payloadFiles: Array<{ path: string; content: string }> = [];

    for (const file of fileList) {
      if (payloadFiles.length >= maxFiles) break;
      const rawRel = ((file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name).replace(/\\/g, '/');
      const relParts = rawRel.split('/').filter(Boolean);
      const trimmedParts = relParts.length > 1 && relParts[0] === folderName ? relParts.slice(1) : relParts;
      if (trimmedParts.length === 0) continue;
      if (trimmedParts.some(p => skipDirs.has(p) || p === '..')) continue;

      const fileName = trimmedParts[trimmedParts.length - 1];
      const lowerName = fileName.toLowerCase();
      if (
        lowerName === '.env' ||
        lowerName.startsWith('.env.') ||
        lowerName.endsWith('.pem') ||
        lowerName.endsWith('.key') ||
        lowerName.startsWith('id_rsa') ||
        lowerName.startsWith('id_ed25519')
      ) {
        continue;
      }
      const dotIdx = lowerName.lastIndexOf('.');
      if (dotIdx >= 0 && binaryExts.has(lowerName.slice(dotIdx))) continue;
      if (file.size > maxFileBytes) continue;
      if (totalBytes + file.size > maxTotalBytes) break;

      try {
        const text = await file.text();
        if (text.includes('\u0000')) continue;
        totalBytes += text.length;
        payloadFiles.push({ path: trimmedParts.join('/'), content: text });
      } catch {
        continue;
      }
    }

    if (payloadFiles.length === 0) {
      toast({
        tone: 'error',
        title: `No code files found in ${folderName}`,
        detail: 'Binary files, node_modules, .git, and .env files are skipped automatically.',
      });
      return false;
    }

    try {
      const res = await fetch(`${apiBase}/api/workspace/upload-folder`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ project_name: folderName, files: payloadFiles }),
      });
      if (!res.ok) {
        toast({
          tone: 'error',
          title: `Couldn't upload ${folderName}`,
          detail: errorDetail(await res.text()),
        });
        return false;
      }
      const data = await res.json();
      setCurrentProjectName(data.current_project);
      setCurrentProjectPath(data.project_path);
      setGitBranch(data.git_branch || 'main');
      setRecentProjects(mergeRecentProjectPaths(userRecentProjects, data.recent_projects || []));
      setIsGitHubWorkspace(false);
      setGithubRepoInfo(null);
      setShowOpenProjectModal(false);
      setOpenTabs([]);
      setActiveTabPath('');
      setEditorContent('');
      editorStates.current.clear();
      tabsRestoredRef.current = data.project_path;
      setTerminals(prev => prev.map(t => ({ ...t, cwd: data.project_path })));
      writeLastProject(data.project_path);
      if (user) {
        void recordProjectOpen({
          project_key: normalizeProjectKey(data.project_path),
          project_path: data.project_path,
          project_name: data.current_project,
          kind: 'uploaded',
          git_branch: data.git_branch || 'main',
          set_as_last: true,
        });
      }

      const treeRes = await fetch(`${apiBase}/api/workspace/tree`);
      if (treeRes.ok) {
        const treeData = await treeRes.json();
        setWorkspaceTree(treeData.tree || []);
      }
      await syncSessionMarkers(data.project_path);

      setTimeout(async () => {
        try {
          const readmeRes = await fetch(`${apiBase}/api/workspace/file?path=README.md`);
          if (readmeRes.ok) {
            const fileData = await readmeRes.json();
            const newTab = {
              path: fileData.path,
              name: fileData.filename,
              content: fileData.content,
              original: fileData.content,
              source: 'workspace' as const,
            };
            setOpenTabs([newTab]);
            setActiveTabPath(fileData.path);
            setEditorContent(fileData.content);
          }
        } catch {}
      }, 150);

      toast({
        tone: 'success',
        title: `Opened ${data.current_project}`,
        detail: `${data.files_uploaded} file(s) imported into hosted workspace.`,
      });
      return true;
    } catch {
      toast({
        tone: 'error',
        title: `Couldn't upload ${folderName}`,
        detail: serviceDown,
      });
      return false;
    }
  };

  // Load the recent list, plus the open project's branch and tree. With no project open, only the recent list loads.
  const fetchProjectsAndTree = async () => {
    const linked = ide.deepLink?.project;
    const isUnifiedOrigin =
      typeof window !== 'undefined' &&
      ['localhost', '127.0.0.1', '[::1]'].includes(window.location.hostname) &&
      window.location.port !== '3000' &&
      window.location.port !== '';
    const rememberedPath = memory?.last_project_path || '';
    const projectPath = currentProjectPath || linked || rememberedPath || (isUnifiedOrigin ? '' : readLastProject());
    setLoadingTree(true);
    try {
      const projRes = await fetch(`${apiBase}/api/workspace/projects`);
      setWorkspaceError(projRes.ok ? null : `The workspace service answered ${projRes.status}. ${errorDetail(await projRes.clone().text())}`);
      if (projRes.ok) {
        const projData = await projRes.json();
        setRecentProjects(mergeRecentProjectPaths(userRecentProjects, projData.recent_projects || []));

        if (projectPath && projData.project_path !== projectPath) {
          // The service restarted or switched folders since this project was opened: reopen it.
          setLoadingTree(false);
          // A link the user followed should say if its folder can't be opened
          await handleOpenProject(projectPath, false, { quiet: projectPath !== linked, openReadme: !ide.deepLink?.file });
          return;
        }

        const activePath = projectPath || (projData.project_path && projData.project_path !== '/workspace' ? projData.project_path : '');
        if (activePath) {
          setCurrentProjectName(projData.current_project || '');
          setCurrentProjectPath(projData.project_path || activePath);
          setGitBranch(projData.git_branch || 'main');
          setTerminals(prev => prev.map(t => ({ ...t, cwd: projData.project_path || t.cwd })));
          let ghFullName: string | null = null;
          if (projData.project_path?.includes('test_codebases/imported')) {
            setIsGitHubWorkspace(true);
            const parts = (projData.current_project || '').split('__');
            if (parts.length === 2) {
              ghFullName = `${parts[0]}/${parts[1]}`;
              setGithubRepoInfo({
                owner: parts[0],
                repo: parts[1],
                full_name: ghFullName,
                default_branch: projData.git_branch || 'main',
                can_push: false,
                is_fork: false,
                stars: 0
              });
            }
          }

          const treeRes = await fetch(`${apiBase}/api/workspace/tree`);
          if (treeRes.ok) {
            const treeData = await treeRes.json();
            setWorkspaceTree(treeData.tree || []);
          }

          await syncSessionMarkers(projData.project_path || activePath);

          const pKey = normalizeProjectKey(projData.project_path || activePath, ghFullName);
          if (tabsRestoredRef.current !== pKey && !ide.deepLink?.file && openTabs.length === 0) {
            await restoreProjectTabs(pKey, false);
          } else if (!tabsRestoredRef.current) {
            tabsRestoredRef.current = pKey;
          }
        }
      }
    } catch (e) {
      setWorkspaceError(serviceDown);
    }
    setLoadingTree(false);
  };

  // Remember the open folder so a refresh or tab switch reopens it
  useEffect(() => {
    if (currentProjectPath) writeLastProject(currentProjectPath);
  }, [currentProjectPath]);

  // Persist open tabs and active tab per user & project (debounced)
  const currentProjectKey = normalizeProjectKey(
    currentProjectPath,
    isGitHubWorkspace ? githubRepoInfo?.full_name : undefined,
  );
  useEffect(() => {
    if (!user || !currentProjectKey || tabsRestoredRef.current !== currentProjectKey) return;
    const timer = setTimeout(() => {
      const persistedPaths = openTabs
        .map(t => t.path)
        .filter(p => p && !p.startsWith('local://'));
      const activeToSave = activeTabPath && !activeTabPath.startsWith('local://') ? activeTabPath : '';
      void saveTabsForProject(currentProjectKey, persistedPaths, activeToSave);
    }, 500);
    return () => clearTimeout(timer);
  }, [user, currentProjectKey, openTabs, activeTabPath, saveTabsForProject]);

  useEffect(() => {
    fetchProjectsAndTree();
    fetchApiKeyStatus();
    // Fetch cached Knowledge Graph if present
    fetch(`${apiBase}/api/workspace/graph`)
      .then(r => r.ok ? r.json() : null)
      .then(d => {
        if (d && d.nodes && d.nodes.length > 0) {
          setKnowledgeGraphData(d);
        }
      })
      .catch(() => {});
  }, [apiBase]);

  // Fetch all searchable files for Quick Open
  const fetchAllFiles = async () => {
    try {
      const res = await fetch(`${apiBase}/api/workspace/all-files`);
      if (res.ok) {
        const data = await res.json();
        setAllFiles(data.files || []);
      }
    } catch (e) {}
  };

  useEffect(() => {
    if (showQuickOpen) {
      fetchAllFiles();
      setQuickOpenQuery('');
      setQuickOpenIndex(0);
      setTimeout(() => quickOpenInputRef.current?.focus(), 50);
    }
  }, [showQuickOpen]);

  // Delete File or Directory
  const handleDeleteItem = async (targetPath: string, isDir: boolean) => {
    const name = targetPath.split('/').pop() || targetPath;
    const confirmed = await confirmDialog({
      title: `Delete ${name}?`,
      body: (
        <>
          <span className="font-mono text-fg-soft break-all">{targetPath}</span>
          {isDir ? ' and everything in it' : ''} will be removed from disk. This can&apos;t be undone.
        </>
      ),
      confirmLabel: 'Delete',
      danger: true,
    });
    if (!confirmed) return;

    try {
      const res = await fetch(`${apiBase}/api/workspace/delete`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: targetPath })
      });
      if (res.ok) {
        setOpenTabs(prev => prev.filter(t => isDir ? !t.path.startsWith(targetPath) : t.path !== targetPath));
        if (isDir ? activeTabPath.startsWith(targetPath) : activeTabPath === targetPath) {
          setActiveTabPath('');
          setEditorContent('');
        }
        fetchProjectsAndTree();
      } else {
        toast({ tone: 'error', title: `Couldn't delete ${name}`, detail: errorDetail(await res.text()) });
      }
    } catch {
      toast({ tone: 'error', title: `Couldn't delete ${name}`, detail: serviceDown });
    }
  };

  // Rename File or Directory: show the inline name input on the row
  const handleRenameItem = (oldPath: string, oldName: string) => {
    setInlineCreateState(null);
    setRenameTarget(oldPath);
    setRenameValue(oldName);
  };

  const cancelRename = () => {
    setRenameTarget(null);
    setRenameValue('');
  };

  const handleConfirmRename = async () => {
    const oldPath = renameTarget;
    if (!oldPath) return;
    const oldName = oldPath.split('/').pop() || oldPath;
    const newName = renameValue;
    if (!newName.trim() || newName.trim() === oldName) {
      cancelRename();
      return;
    }

    const parts = oldPath.split('/');
    parts[parts.length - 1] = newName.trim();
    const newPath = parts.join('/');

    try {
      const res = await fetch(`${apiBase}/api/workspace/rename`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ old_path: oldPath, new_path: newPath })
      });
      if (res.ok) {
        setOpenTabs(prev => prev.map(t => {
          if (t.path === oldPath) {
            return { ...t, path: newPath, name: newName.trim() };
          }
          if (t.path.startsWith(oldPath + '/')) {
            const updated = newPath + t.path.substring(oldPath.length);
            return { ...t, path: updated };
          }
          return t;
        }));
        if (activeTabPath === oldPath) {
          setActiveTabPath(newPath);
        }
        cancelRename();
        fetchProjectsAndTree();
      } else {
        toast({ tone: 'error', title: `Couldn't rename ${oldName}`, detail: `${errorDetail(await res.text())} Pick another name or press Esc.` });
      }
    } catch {
      toast({ tone: 'error', title: `Couldn't rename ${oldName}`, detail: serviceDown });
    }
  };

  // Confirm inline creation of file or folder
  const handleConfirmInlineCreate = async () => {
    if (!inlineCreateState || !inlineCreateName.trim()) {
      setInlineCreateState(null);
      setInlineCreateName('');
      return;
    }
    const { parentPath, isDir } = inlineCreateState;
    const cleanName = inlineCreateName.trim();
    const fullPath = parentPath ? `${parentPath}/${cleanName}` : cleanName;

    try {
      const res = await fetch(`${apiBase}/api/workspace/create`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: fullPath, is_directory: isDir })
      });
      if (res.ok) {
        setInlineCreateState(null);
        setInlineCreateName('');
        fetchProjectsAndTree();
        if (!isDir) {
          handleOpenFile(fullPath);
        }
      } else {
        toast({ tone: 'error', title: `Couldn't create ${cleanName}`, detail: `${errorDetail(await res.text())} Pick another name or press Esc.` });
      }
    } catch {
      toast({ tone: 'error', title: `Couldn't create ${cleanName}`, detail: serviceDown });
    }
  };

  return {
    fetchProjectsAndTree,
    handleOpenProject,
    handleUploadLocalFolder,
    fetchAllFiles,
    handleDeleteItem,
    handleRenameItem,
    handleConfirmRename,
    cancelRename,
    handleConfirmInlineCreate,
  };
}

export type ProjectApi = ReturnType<typeof useProjectActions>;
