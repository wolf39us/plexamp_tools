/**
 * Plexamp Toolbox - Frontend Application
 */

let currentTab = 'dashboard';
let activeTaskId = null;
let taskPollInterval = null;
let duplicateGroupsData = [];
let globalLibraryScanRunning = false;
let orphanedSidecarsData = [];
let emptyDirsData = [];
let sidecarScanComplete = false;
let sidecarScanBusy = false;
let emptyDirScanComplete = false;
let emptyDirScanBusy = false;
let historyData = [];
let albumGenreAlbums = [];
let albumGenreSelectedPath = '';
let albumGenreScanInProgress = false;
let albumGenreScanLoaded = false;
let savedGenreValues = { primary: [], subgenre: [], style: [] };
const uiSidebarItems = [
  ['duplicates', 'Duplicate Studio'],
  ['genrecollapser', 'Genre Collapser'], ['albumgenres', 'Album Genres'],
  ['playlistrating', 'Playlist Rating Cleanup'], ['playlistmoods', 'Playlist Moods'],
  ['playlistorganizer', 'Playlist Organizer'], ['playlistexport', 'Playlist Export'],
  ['audioid', 'Audio Identification'],
  ['releasedates', 'Release Dates'], ['sidecars', 'Orphans & Clean'],
  ['plex', 'Plex Sync'], ['plexdups', 'Plex Album Refresh'], ['history', 'Job History']
];
const uiDashboardItems = [
  ['libraryscan', 'Global Full Scan'], ['duplicates', 'Duplicate Studio'],
  ['genrecollapser', 'Genre Collapser'], ['albumgenres', 'Album Genres'],
  ['playlistrating', 'Playlist Rating Cleanup'], ['playlistmoods', 'Playlist Moods'],
  ['playlistorganizer', 'Playlist Organizer'], ['playlistexport', 'Playlist Export'],
  ['audioid', 'Audio Identification'],
  ['releasedates', 'Release Dates'], ['sidecars', 'Orphans & Clean'],
  ['plex', 'Plex Sync'], ['plexdups', 'Plex Album Refresh'], ['history', 'Job History']
];

// DOM Elements
document.addEventListener('DOMContentLoaded', () => {
  initNavigation();
  initDashboard();
  initDuplicates();
  document.getElementById('global-library-scan-btn').addEventListener('click', () => startGlobalLibraryScan());
  initGenreCollapser();
  initGenreTrackEditor();
  initAlbumGenres();
  initPlaylistMoods();
  initPlaylistOrganizer();
  initPlaylistRatingCleanup();
  initAudioIdentification();
  initReleaseDates();
  initSidecars();
  initPlex();
  initPlexDuplicateRefresh();
  initHistory();
  const settingsReady = initSettings();
  initModal();
  initDebugLogging();
  initServiceControls();

  settingsReady.then(initToolbox);
  startTaskPolling();
});

// ----------------- Toast Notifications -----------------
function showToast(message, type = 'info', action = null) {
  const container = document.getElementById('toast-container');
  const toast = document.createElement('div');
  toast.className = `toast ${type}`;
  const text = document.createElement('span');
  text.textContent = message;
  toast.appendChild(text);
  if (action?.label && typeof action.onClick === 'function') {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'toast-action';
    button.textContent = action.label;
    button.addEventListener('click', () => {
      action.onClick();
      toast.remove();
    });
    toast.appendChild(button);
  }
  container.appendChild(toast);
  setTimeout(() => {
    toast.remove();
  }, 4000);
}

function showTaskLog(task) {
  updateModalWithTask(task);
  document.getElementById('task-modal').classList.remove('hidden');
}

function updateAlbumGenreScanToast(task) {
  const container = document.getElementById('toast-container');
  let toast = document.getElementById('album-genre-scan-toast');
  if (!toast) {
    toast = document.createElement('div');
    toast.id = 'album-genre-scan-toast';
    toast.className = 'toast info album-scan-toast';
    toast.innerHTML = '<div class="album-scan-toast-copy"><strong>Scanning albums</strong><span id="album-scan-toast-message"></span><div class="album-scan-progress"><div id="album-scan-toast-bar"></div></div></div><span id="album-scan-toast-percent">0%</span>';
    container.appendChild(toast);
  }
  const progress = Math.max(0, Math.min(100, Number(task.progress) || 0));
  document.getElementById('album-scan-toast-message').textContent = task.message || 'Finding album folders…';
  document.getElementById('album-scan-toast-bar').style.width = `${progress}%`;
  document.getElementById('album-scan-toast-percent').textContent = `${progress}%`;
}

function removeAlbumGenreScanToast() {
  document.getElementById('album-genre-scan-toast')?.remove();
}

function initDebugLogging() {
  const checkbox = document.getElementById('global-debug-logging');
  checkbox.checked = localStorage.getItem('verboseJobLogs') === 'true';
  checkbox.addEventListener('change', () => localStorage.setItem('verboseJobLogs', checkbox.checked ? 'true' : 'false'));
}

function debugLoggingEnabled() {
  return document.getElementById('global-debug-logging')?.checked || false;
}

async function cancelTask(taskId) {
  if (!taskId) return;
  try {
    const res = await fetch('/api/tasks/cancel', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ task_id: taskId })
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
    showToast('Cancellation requested; the job will stop at its next safe point.', 'info');
    checkRunningTasks();
  } catch (e) { showToast(`Could not cancel job: ${e.message}`, 'error'); }
}

// ----------------- Navigation -----------------
function initNavigation() {
  document.querySelectorAll('.nav-item').forEach(btn => {
    btn.addEventListener('click', () => {
      const tab = btn.dataset.tab;
      switchTab(tab);
    });
  });
}

function switchTab(tabId) {
  if (!document.getElementById('tab-' + tabId)) tabId = 'dashboard';
  navigateTool(tabId);
  currentTab = tabId;
  document.querySelectorAll('.nav-item').forEach(b => {
    b.classList.toggle('active', b.dataset.tab === tabId);
  });
  document.querySelectorAll('.tab-pane').forEach(p => {
    p.classList.toggle('active', p.id === `tab-${tabId}`);
  });

  const titles = {
    dashboard: ['Dashboard', 'Overview of your local music library and toolkit status'],
    duplicates: ['Duplicate Studio', 'Compare and resolve audio track duplicates side-by-side'],
    genrecollapser: ['Genre Collapser', 'Map Plex genre names to primary genres'],
    albumgenres: ['Album Genres', 'Set ordered genre tags across each album’s audio files'],
    playlistrating: ['Playlist Rating Cleanup', 'Preview and remove low rated tracks from selected Plex playlists'],
    playlistmoods: ['Playlist Moods', 'Set Plex track moods using regular audio playlists'],
    playlistexport: ['Playlist Export', 'Download a snapshot of your Plex audio playlists'],
    playlistorganizer: ['Playlist Organizer', 'Sort, export, and audit Plex playlists'],
    audioid: ['Audio Identification', 'Identify a selected track against Shazam’s music catalog'],
    releasedates: ['Canonical Release Dates', 'Resolve remaster date jumps and unify split MusicBrainz release IDs'],
    sidecars: ['Orphans & Clean', 'Prune abandoned .lrc lyrics, unlinked artwork, and empty directories'],
    plex: ['Plex Sync', 'Synchronize newly added music and refresh Plex Media Server libraries'],
    plexdups: ['Plex Album Refresh', 'Cycle duplicate album folders through a Plex library scan'],
    history: ['Job History', 'Audit log and execution history of all background and sync tasks'],
    settings: ['Settings', 'Configure library paths, Plex server credentials, and detection sensitivities']
  };

  if (titles[tabId]) {
    document.getElementById('current-page-title').textContent = titles[tabId][0];
    document.getElementById('current-page-desc').textContent = titles[tabId][1];
  }

  // Load tab-specific data on activation
  if (tabId === 'duplicates') {
    loadDuplicateGroups();
  } else if (tabId === 'dashboard') {
    loadSystemStatus();
  } else if (tabId === 'audioid') {
    loadAudioIdentificationFiles();
  } else if (tabId === 'history') {
    loadHistory();
    loadSchedules();
  }
  if (tabId === 'genrecollapser') { loadGenreCollapser(); loadGenreTrackPage(); loadGenreTrackBackups(); }
  if (tabId === 'albumgenres' && !albumGenreScanInProgress) loadAlbumGenreCache();
  if (tabId === 'sidecars') loadOrphans();
  if (tabId === 'playlistexport') loadExportPlaylists();
  if (tabId === 'playlistmoods') loadPlaylistMoods();
  if (tabId === 'playlistrating') loadPlaylistRatingCleanup();
  if (tabId === 'plexdups') loadPlexDuplicateStatus();
}

// ----------------- Task Polling & Modal -----------------
function startTaskPolling() {
  if (taskPollInterval) clearInterval(taskPollInterval);
  taskPollInterval = setInterval(checkRunningTasks, 1500);
}

async function checkRunningTasks() {
  try {
    const res = await fetch('/api/tasks');
    const tasks = await res.json();
    const running = tasks.filter(t => t.status === 'running');
    refreshFinishedJobs(tasks, activeTaskId);
    showScanProgress(running.find(task => task.tool === 'libraryscan'));
    const albumScanTask = running.find(t => t.id.startsWith('albumgenres-scan-'));
    if (albumScanTask) updateAlbumGenreScanToast(albumScanTask);

    const banner = document.getElementById('active-task-container');
    if (running.length > 0) {
      const current = running.find(task => task.id === activeTaskId) || running[0];
      activeTaskId = current.id;
      banner.classList.remove('hidden');
      document.getElementById('active-task-name').textContent = current.message || current.name;
      document.getElementById('active-task-bar').style.width = `${current.progress || 0}%`;
      const cancelButton = document.getElementById('cancel-active-task-btn');
      cancelButton.disabled = !!current.cancel_requested;
      cancelButton.textContent = current.cancel_requested ? 'Stopping…' : 'Cancel';

      // Update modal if open
      const modal = document.getElementById('task-modal');
      if (!modal.classList.contains('hidden')) {
        updateModalWithTask(current);
      }
    } else {
      banner.classList.add('hidden');
      if (activeTaskId && !tasks.some(task => task.id === activeTaskId)) activeTaskId = null;
      if (activeTaskId) {
        // Just finished
        const finishedTaskId = activeTaskId;
        const lastTask = await api('/api/tasks/' + encodeURIComponent(finishedTaskId));
        recentActivity();
        if (currentTab === 'history') loadSchedules();
        if (lastTask.tool === 'libraryscan' && lastTask.status === 'error') { globalLibraryScanRunning=false; handleTaskFinished(lastTask); }
        if (lastTask && lastTask.status === 'completed') {
          updateModalWithTask(lastTask);
          if (lastTask.id.startsWith('library-scan-')) {
            globalLibraryScanRunning = false;
            document.getElementById('global-library-scan-btn').disabled = false;
            document.getElementById('btn-full-scan-duplicates').disabled = false;
            document.getElementById('btn-scan-duplicates').disabled = false;
          }
          if (lastTask.id.startsWith('dup-scan-')) {
            document.getElementById('btn-scan-duplicates').disabled = false;
            document.getElementById('btn-full-scan-duplicates').disabled = false;
          }
          if (lastTask.id.startsWith('albumgenres-scan-')) {
            removeAlbumGenreScanToast();
            showToast(
              `Album scan complete: ${lastTask.data?.albums?.length || 0} found, ${lastTask.data?.refreshed || 0} updated, ${lastTask.data?.reused || 0} reused from cache.`,
              'success'
            );
          } else {
            showToast(`${lastTask.name} finished!`, 'success');
          }
          handleTaskFinished(lastTask);
        } else if (lastTask && lastTask.status === 'error') {
          updateModalWithTask(lastTask);
          if (lastTask.id.startsWith('library-scan-')) {
            globalLibraryScanRunning = false;
            document.getElementById('global-library-scan-btn').disabled = false;
            document.getElementById('btn-full-scan-duplicates').disabled = false;
            document.getElementById('btn-scan-duplicates').disabled = false;
          }
          if (lastTask.id.startsWith('dup-scan-')) {
            document.getElementById('btn-scan-duplicates').disabled = false;
            document.getElementById('btn-full-scan-duplicates').disabled = false;
          }
          if (lastTask.id.startsWith('albumgenres-scan-')) {
            albumGenreScanInProgress = false;
            removeAlbumGenreScanToast();
          }
          if (lastTask.id.startsWith('sidecar-scan')) {
            document.getElementById('btn-scan-sidecars').disabled = false;
            sidecarScanBusy = false;
            sidecarScanComplete = false;
            document.getElementById('sidecars-counter').textContent = `Scan failed: ${lastTask.message}`;
          }
          if (lastTask.id.startsWith('sidecar-empty-scan-')) {
            emptyDirScanBusy = false;
            emptyDirScanComplete = false;
            document.getElementById('btn-scan-sidecars').disabled = false;
            document.getElementById('sidecars-counter').textContent = `Empty folder scan failed: ${lastTask.message}`;
            renderSidecars();
          }
          showToast(`${lastTask.name} failed: ${lastTask.message}`, 'error', {
            label: 'View Log',
            onClick: () => showTaskLog(lastTask),
          });
        } else if (lastTask && lastTask.status === 'cancelled') {
          updateModalWithTask(lastTask);
          if (lastTask.id.startsWith('library-scan-')) {
            globalLibraryScanRunning = false;
            document.getElementById('global-library-scan-btn').disabled = false;
            document.getElementById('btn-full-scan-duplicates').disabled = false;
            document.getElementById('btn-scan-duplicates').disabled = false;
          }
          if (lastTask.id.startsWith('dup-scan-')) {
            document.getElementById('btn-scan-duplicates').disabled = false;
            document.getElementById('btn-full-scan-duplicates').disabled = false;
          }
          if (lastTask.id.startsWith('albumgenres-scan-')) {
            albumGenreScanInProgress = false;
            albumGenreScanLoaded = false;
            removeAlbumGenreScanToast();
          }
          if (lastTask.id.startsWith('sidecar-scan-') || lastTask.id.startsWith('sidecar-empty-scan-')) {
            document.getElementById('btn-scan-sidecars').disabled = false;
            if (lastTask.id.startsWith('sidecar-empty-scan-')) emptyDirScanBusy = false;
            else { sidecarScanBusy = false; sidecarScanComplete = false; }
            renderSidecars();
          }
          showToast(`${lastTask.name} cancelled`, 'warning');
          if (lastTask.id.startsWith('releasedates-apply') && lastTask.data?.applied_album_dirs?.length) {
            const appliedPaths = new Set(lastTask.data.applied_album_dirs.map(path => String(path)));
            if (releaseDatesScanResult) {
              releaseDatesScanResult.albums = (releaseDatesScanResult.albums || []).filter(album => !appliedPaths.has(String(album.album_dir)));
              releaseDatesScanResult.problem_count = releaseDatesScanResult.albums.length;
              renderReleaseDates(releaseDatesScanResult, releaseDatesScanId);
            }
            loadLatestReleaseDatesResults();
            loadReleaseDatesBackups();
            loadSystemStatus();
          }
          if (currentTab === 'history') loadHistory();
        }
        if (activeTaskId === finishedTaskId) activeTaskId = null;
      }
    }
  } catch (e) {
    console.error('Task check error:', e);
  }
}

function handleTaskFinished(task) {
  if (currentTab === 'genrecollapser' && !gcTrackJob && !gcSyncTask) {
    loadGenreCollapser();
    loadGenreTrackPage();
  }
  if (task.id.startsWith('library-scan-')) {
    duplicateGroupsData = [];
    loadDuplicateGroups();
    albumGenreScanLoaded = false;
    if (currentTab === 'albumgenres') loadAlbumGenreCache();
    audioIdFileListLoaded = false;
    emptyDirScanComplete = false;
    emptyDirsData = [];
    if (currentTab === 'audioid') loadAudioIdentificationFiles();
    if (currentTab === 'sidecars') loadOrphans();
    loadLatestReleaseDatesResults();
    loadSystemStatus();
  } else if (task.id.startsWith('albumgenres-scan-')) {
    albumGenreScanInProgress = false;
    albumGenreAlbums = task.data?.albums || [];
    albumGenreScanLoaded = true;
    renderAlbumGenreChoices();
  } else if (task.id.startsWith('dup-scan')) {
    document.getElementById('btn-scan-duplicates').disabled = false;
    document.getElementById('btn-full-scan-duplicates').disabled = false;
    loadDuplicateGroups();
    loadSystemStatus();
  } else if (task.id.startsWith('releasedates-scan')) {
    if (task.data) {
      renderReleaseDates(task.data, task.id);
    }
    loadSystemStatus();
  } else if (task.id.startsWith('releasedates-apply')) {
    const applied = task.data?.applied || 0;
    const failed = task.data?.failed || 0;
    const appliedPaths = new Set((task.data?.applied_album_dirs || []).map(path => String(path)));
    if (releaseDatesScanResult && appliedPaths.size) {
      const before = releaseDatesScanResult.albums || [];
      releaseDatesScanResult.albums = before.filter(album => !appliedPaths.has(String(album.album_dir)));
      const removed = before.length - releaseDatesScanResult.albums.length;
      releaseDatesScanResult.problem_count = releaseDatesScanResult.albums.length;
      releaseDatesScanResult.clean_albums = (releaseDatesScanResult.clean_albums || 0) + removed;
      releaseDatesScanResult.applied_count = (releaseDatesScanResult.applied_count || 0) + removed;
      renderReleaseDates(releaseDatesScanResult, releaseDatesScanId);
    }
    showToast(
      failed ? `Verified ${task.data?.applied_files || 0} file(s); ${failed} album(s) failed verification.` : `Verified tags on ${task.data?.applied_files || 0} file(s); changed ${task.data?.changed_files || 0} file(s) across ${applied} album(s).`,
      failed ? 'warning' : 'success',
      failed ? { label: 'View Log', onClick: () => showTaskLog(task) } : null
    );
    loadLatestReleaseDatesResults();
    loadReleaseDatesBackups();
    loadSystemStatus();
  } else if (task.id.startsWith('sidecar-empty-scan-')) {
    sidecarScanBusy = false;
    emptyDirScanBusy = false;
    emptyDirScanComplete = !!task.data;
    emptyDirsData = task.data?.empty_dirs || [];
    renderSidecars();
    document.getElementById('sidecars-counter').textContent =
      `Found ${emptyDirsData.length} empty folder(s) after sidecar cleanup`;
    loadSystemStatus();
  } else if (task.id.startsWith('sidecar-scan-')) {
    sidecarScanBusy = false;
    if (task.data) {
      orphanedSidecarsData = task.data.orphans || [];
      emptyDirsData = [];
      emptyDirScanComplete = false;
      sidecarScanComplete = true;
      renderSidecars();
      if (orphanedSidecarsData.length) {
        document.getElementById('sidecars-counter').textContent =
          `Found ${orphanedSidecarsData.length} sidecar(s). Delete them to check for empty folders.`;
      } else {
        document.getElementById('sidecars-counter').textContent =
          'No orphaned sidecars found. Checking for empty folders…';
        startEmptyFoldersScan();
      }
    }
    loadSystemStatus();
  } else if (task.id.startsWith('plex-recent')) {
    const consoleBox = document.getElementById('plex-console');
    consoleBox.textContent += `\n[${new Date().toLocaleTimeString()}] Incremental scan finished: refreshed ${task.data?.total || 0} artist(s).`;
    loadSystemStatus();
  }
  if (currentTab === 'history') {
    loadHistory();
  }
}

let audioIdentificationFiles = [];
let audioIdPage = 0;
let audioIdFileListLoaded = false;
function initAudioIdentification() {
  document.getElementById('btn-refresh-audioid-files').addEventListener('click', () => loadAudioIdentificationFiles(true));
  document.getElementById('audioid-search').addEventListener('input', () => { audioIdPage = 0; renderAudioIdentificationFiles(); });
  document.getElementById('audioid-prev').addEventListener('click', () => { audioIdPage = Math.max(0, audioIdPage - 1); renderAudioIdentificationFiles(); });
  document.getElementById('audioid-next').addEventListener('click', () => { audioIdPage += 1; renderAudioIdentificationFiles(); });
  document.getElementById('audioid-tbody').addEventListener('click', event => {
    const button = event.target.closest('[data-audioid-identify]');
    if (button) {
      identifyOneAudioFile(button.dataset.audioidIdentify);
      return;
    }
    const reviewButton = event.target.closest('[data-audioid-review-tags]');
    if (reviewButton) {
      const item = audioIdentificationFiles.find(file => file.path === reviewButton.dataset.audioidReviewTags);
      if (item) { item.reviewingTags = !item.reviewingTags; renderAudioIdentificationFiles(); }
      return;
    }
    const applyButton = event.target.closest('[data-audioid-apply-tags]');
    if (applyButton) { applyReviewedAudioTags(applyButton.dataset.audioidApplyTags); return; }
    const restoreButton = event.target.closest('[data-audioid-restore-tags]');
    if (restoreButton) restoreAudioTags(restoreButton.dataset.audioidRestoreTags);
  });
}

async function loadAudioIdentificationFiles(force = false) {
  if (audioIdFileListLoaded && !force) return;
  const tbody = document.getElementById('audioid-tbody');
  tbody.innerHTML = '<tr><td colspan="3" class="empty-state">Listing audio file paths…</td></tr>';
  document.getElementById('audioid-counter').textContent = 'Listing files…';
  try {
    const res = await fetch('/api/audioid/files' + (force ? '?refresh=1' : ''));
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
    audioIdentificationFiles = (data.files || []).map(path => ({ path, matches: null, error: '', loading: false, reviewingTags: false }));
    audioIdFileListLoaded = true;
    audioIdPage = 0;
    renderAudioIdentificationFiles();
  } catch (e) {
    audioIdFileListLoaded = false;
    tbody.innerHTML = `<tr><td colspan="3" class="empty-state">Could not list audio files: ${escapeHtml(e.message)}</td></tr>`;
    document.getElementById('audioid-counter').textContent = 'File list unavailable';
  }
}

async function identifyOneAudioFile(path) {
  const item = audioIdentificationFiles.find(file => file.path === path);
  if (!item || item.loading) return;
  item.loading = true;
  item.error = '';
  renderAudioIdentificationFiles();
  try {
    const res = await fetch('/api/audioid/identify', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ path })
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
    item.matches = data.matches || [];
    item.differences = data.differences || [];
    item.scanStatus = item.differences.length ? 'different' : (item.matches.length ? 'match' : 'unmatched');
    item.reviewingTags = false;
    item.appliedBackup = '';
    refreshEditedFiles();
  } catch (e) {
    item.error = e.message;
  } finally {
    item.loading = false;
    renderAudioIdentificationFiles();
  }
}

async function applyReviewedAudioTags(path) {
  const item = audioIdentificationFiles.find(file => file.path === path);
  const row = [...document.querySelectorAll('#audioid-tbody tr')].find(tr => tr.querySelector('[data-audioid-apply-tags]')?.dataset.audioidApplyTags === path);
  const match = item?.matches?.[0];
  if (!item || !match || !row) return;
  const tags = {};
  row.querySelectorAll('[data-audioid-tag-enabled]:checked').forEach(input => {
    const valueInput = row.querySelector(`[data-audioid-tag-value="${input.dataset.tagKey}"]`);
    const value = valueInput?.value.trim();
    if (value) tags[input.dataset.tagKey] = value;
  });
  const selectedKeys = Object.keys(tags);
  if (!selectedKeys.length) return showToast('Select at least one tag to apply.', 'warning');
  const clearOtherTags = !!row.querySelector('[data-audioid-clear-tags]')?.checked;
  const replaceMessage = clearOtherTags ? ' Other tags not selected below will be removed; the current Genre is preserved unless you select Genre.' : '';
  if (!confirm(`Apply ${selectedKeys.join(', ')} from Shazam to this file?${replaceMessage} A backup of the existing tags will be created first.\n\n${path}`)) return;
  const button = row.querySelector('[data-audioid-apply-tags]');
  button.disabled = true;
  button.textContent = 'Applying…';
  try {
    const res = await fetch('/api/audioid/apply-tags', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, tags, clear_other_tags: clearOtherTags })
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
    item.appliedBackup = data.backup_path;
    item.appliedTags = data.applied || tags;
    item.appliedClearOtherTags = clearOtherTags;
    item.reviewingTags = false;
    renderAudioIdentificationFiles();
    refreshEditedFiles();
    showToast(`Applied ${Object.keys(item.appliedTags).length} tag(s) from Shazam. Backup saved.`, 'success');
  } catch (error) {
    button.disabled = false;
    button.textContent = 'Apply selected tags';
    showToast(`Could not apply tags: ${error.message}`, 'error');
  }
}

async function restoreAudioTags(path) {
  const item = audioIdentificationFiles.find(file => file.path === path);
  if (!item?.appliedBackup) return;
  if (!confirm(`Restore the tags saved before the Shazam update?\n\n${path}`)) return;
  try {
    const res = await fetch('/api/audioid/restore-tags', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, backup_path: item.appliedBackup })
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
    item.appliedBackup = '';
    refreshEditedFiles();
    item.appliedTags = null;
    item.appliedClearOtherTags = false;
    renderAudioIdentificationFiles();
    showToast('Original tags restored from the saved backup.', 'success');
  } catch (error) {
    showToast(`Could not restore tags: ${error.message}`, 'error');
  }
}

function renderAudioIdentificationFiles() {
  const tbody = document.getElementById('audioid-tbody');
  if (!tbody) return;
  const query = document.getElementById('audioid-search').value.trim().toLowerCase();
  const rows = audioIdentificationFiles.filter(item => !query || item.path.toLowerCase().includes(query));
  if (!audioIdentificationFiles.length) {
    tbody.innerHTML = '<tr><td colspan="3" class="empty-state">No supported audio files found in the configured music folder.</td></tr>';
    document.getElementById('audioid-counter').textContent = '0 files';
    document.getElementById('audioid-page').textContent = 'Page 0 of 0';
    document.getElementById('audioid-prev').disabled = true;
    document.getElementById('audioid-next').disabled = true;
    return;
  }
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="3" class="empty-state">No file paths match your search.</td></tr>';
    document.getElementById('audioid-page').textContent = 'Page 0 of 0';
    document.getElementById('audioid-prev').disabled = true;
    document.getElementById('audioid-next').disabled = true;
    return;
  }
  const pageSize = 200;
  const pageCount = Math.ceil(rows.length / pageSize);
  audioIdPage = Math.min(audioIdPage, pageCount - 1);
  const pageRows = rows.slice(audioIdPage * pageSize, (audioIdPage + 1) * pageSize);
  tbody.innerHTML = pageRows.map(item => {
    const key = escapeHtml(item.path);
    const candidates = (item.matches || []).map(match => {
      const score = Number.isFinite(Number(match.score)) ? ` <span class="status-badge">${Math.round(Number(match.score) * 100)}%</span>` : '';
      const url = /^https?:\/\//i.test(match.url || '') ? `<a href="${escapeHtml(match.url)}" target="_blank" rel="noopener noreferrer">Open Shazam</a>` : '';
      return `<div class="audioid-candidate"><strong>${escapeHtml(match.artist || 'Unknown artist')} — ${escapeHtml(match.title || 'Untitled')}</strong>${score} ${url}</div>`;
    }).join('') || (item.error
      ? `<span class="text-muted">${escapeHtml(item.error)}</span>`
      : item.matches === null ? '<span class="text-muted">Not checked yet</span>' : '<span class="text-muted">No Shazam match found</span>');
    const comparison = item.differences?.length
      ? `<div class="audioid-differences"><strong>Tag differences</strong>${item.differences.map(diff => `<div><b>${escapeHtml(diff.field)}</b>: current “${escapeHtml(diff.current || '∅')}” → Shazam “${escapeHtml(diff.suggested)}”</div>`).join('')}</div>`
      : item.scanStatus === 'match' ? '<div class="audioid-comparison-ok">Compared tags match Shazam’s returned fields.</div>' : '';
    const button = item.loading ? '<button class="btn btn-sm btn-secondary" disabled>Listening…</button>' : `<button class="btn btn-sm btn-secondary" data-audioid-identify="${key}">${item.matches === null && !item.error ? 'Identify with Shazam' : 'Try Shazam again'}</button>`;
    const match = item.matches?.[0];
    const writableAudio = /\.(flac|mp3|m4a)$/i.test(item.path);
    const reviewButton = writableAudio && match?.tags && Object.keys(match.tags).length
      ? `<button class="btn btn-sm btn-primary" data-audioid-review-tags="${key}">Review tags from Shazam</button>` : '';
    const tagPanel = item.reviewingTags && writableAudio && match?.tags ? renderShazamTagReview(item.path, match.tags) : '';
    const appliedNote = item.appliedBackup ? `<div class="text-muted audioid-backup-note">Tags applied${item.appliedClearOtherTags ? ' and other tags removed' : ''}; original tags backed up. <button class="btn btn-sm btn-secondary" data-audioid-restore-tags="${key}">Undo</button></div>` : '';
    return `<tr><td>${button}</td><td class="audioid-path">${key}</td><td>${candidates}${comparison}<div class="audioid-tag-actions">${reviewButton}${appliedNote}</div>${tagPanel}</td></tr>`;
  }).join('');
  document.getElementById('audioid-counter').textContent = `${rows.length} shown / ${audioIdentificationFiles.length} audio file(s); ${audioIdentificationFiles.filter(item => item.matches !== null || item.error).length} checked`;
  document.getElementById('audioid-page').textContent = `Page ${audioIdPage + 1} of ${pageCount}`;
  document.getElementById('audioid-prev').disabled = audioIdPage === 0;
  document.getElementById('audioid-next').disabled = audioIdPage >= pageCount - 1;
}

function renderShazamTagReview(path, tags) {
  const fields = Object.entries(tags).filter(([key, value]) => value && ['ARTIST', 'TITLE', 'ALBUM', 'DATE', 'GENRE', 'ISRC'].includes(key));
  if (!fields.length) return '';
  const escapedPath = escapeHtml(path);
  const controls = fields.map(([key, value]) => `<label class="audioid-tag-field"><input type="checkbox" data-audioid-tag-enabled data-tag-key="${key}" ${key === 'GENRE' ? '' : 'checked'}><span>${key}</span><input type="text" data-audioid-tag-value="${key}" value="${escapeHtml(value)}" maxlength="512"></label>`).join('');
  return `<div class="audioid-tag-review"><strong>Proposed values · Source: Shazam</strong><p class="text-muted">Choose and edit the fields to write. Genre is unchecked by default and is preserved from the file unless you select Genre. Other unselected tags are cleared when the option below is enabled. A backup is made first and can be restored with Undo.</p><label class="audioid-clear-tags"><input type="checkbox" data-audioid-clear-tags> Remove all other tags</label><div class="audioid-tag-fields">${controls}</div><button class="btn btn-sm btn-primary" data-audioid-apply-tags="${escapedPath}">Apply selected tags</button></div>`;
}

function initServiceControls() {
  const button = document.getElementById('restart-server-btn');
  button.addEventListener('click', async () => {
    if (!confirm('Restart the Plexamp Toolbox service now? Any in-progress jobs will stop.')) return;
    button.disabled = true;
    button.textContent = 'Restarting…';
    try {
      const res = await fetch('/api/service/restart', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}'
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
      for (let attempt = 0; attempt < 30; attempt++) {
        await new Promise(resolve => setTimeout(resolve, 500));
        try {
          const health = await fetch('/api/auth', { cache: 'no-store' });
          if (health.ok) {
            window.location.reload();
            return;
          }
        } catch (_) {}
      }
      throw new Error('The service did not come back within 15 seconds.');
    } catch (error) {
      button.disabled = false;
      button.textContent = 'Restart Service';
      showToast(`Could not restart service: ${error.message}`, 'error');
    }
  });
}

function initModal() {
  document.getElementById('view-task-log-btn').addEventListener('click', () => {
    if (activeTaskId) {
      openTaskModal(activeTaskId);
    }
  });

  document.getElementById('modal-close-btn').addEventListener('click', closeModal);
  document.getElementById('modal-dismiss-btn').addEventListener('click', closeModal);
  document.getElementById('cancel-active-task-btn').addEventListener('click', () => cancelTask(activeTaskId));
  document.getElementById('modal-cancel-task-btn').addEventListener('click', () => cancelTask(activeTaskId));
}

async function openTaskModal(taskId) {
  const modal = document.getElementById('task-modal');
  activeTaskId = taskId;
  modal.classList.remove('hidden');
  try {
    const res = await fetch(`/api/tasks/${taskId}`);
    const task = await res.json();
    updateModalWithTask(task);
  } catch (e) {
    console.error(e);
  }
}

function updateModalWithTask(task) {
  document.getElementById('modal-task-title').textContent = task.name;
  document.getElementById('modal-progress-bar').style.width = `${task.progress || 0}%`;
  document.getElementById('modal-task-message').textContent = task.message;
  document.getElementById('modal-console').textContent = (task.logs || []).join('\n') || '[No logs yet]';
  const consoleBox = document.getElementById('modal-console');
  consoleBox.scrollTop = consoleBox.scrollHeight;
  const cancelButton = document.getElementById('modal-cancel-task-btn');
  cancelButton.classList.toggle('hidden', task.status !== 'running');
  cancelButton.disabled = !!task.cancel_requested;
  cancelButton.textContent = task.cancel_requested ? 'Stopping…' : 'Cancel Job';
}

function closeModal() {
  document.getElementById('task-modal').classList.add('hidden');
}

// ----------------- Dashboard -----------------
async function initDashboard() {
  // Event listeners if any
}

async function loadSystemStatus() {
  try {
    const res = await fetch('/api/status');
    const data = await res.json();

    displayStatus(data);
    if (currentTab === 'dashboard') {
      recentActivity();
      refreshStats();
    }
    // Update last run badges
    if (data.last_runs) {
      updateLastRunBadges(data.last_runs);
    }
  } catch (e) {
    console.error('Failed to load status:', e);
  }
}

function formatRelativeTime(timestamp) {
  if (!timestamp) return 'Never';
  const now = Date.now() / 1000;
  const diff = now - timestamp;
  if (diff < 60) return 'Just now';
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`;
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`;
  const d = new Date(timestamp * 1000);
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

function updateLastRunBadges(lastRuns) {
  const tools = [
    { key: 'libraryscan', dashId: 'dash-last-run-libraryscan' },
    { key: 'duplicates', dashId: 'dash-last-run-duplicates', pillId: 'last-run-pill-duplicates' },
    { key: 'releasedates', dashId: 'dash-last-run-releasedates', pillId: 'last-run-pill-releasedates' },
    { key: 'sidecars', dashId: 'dash-last-run-sidecars', pillId: 'last-run-pill-sidecars' },
    { key: 'plex_recent', dashId: 'dash-last-run-plex', pillId: 'last-run-pill-plex', altKey: 'plex_full' }
  ];

  tools.forEach(t => {
    let job = lastRuns[t.key];
    const shared = lastRuns.libraryscan;
    if (['duplicates','sidecars','releasedates'].includes(t.key) && shared?.status === 'completed' &&
        (!job || shared.started_at > job.started_at)) job = shared;
    if (!job && t.altKey && lastRuns[t.altKey]) {
      job = lastRuns[t.altKey];
    } else if (job && t.altKey && lastRuns[t.altKey]) {
      if (lastRuns[t.altKey].started_at > job.started_at) {
        job = lastRuns[t.altKey];
      }
    }

    const dashEl = document.getElementById(t.dashId);
    const pillEl = document.getElementById(t.pillId);

    if (job) {
      const timeStr = formatRelativeTime(job.started_at);
      const statusIcon = job.status === 'completed' ? '✓' : (job.status === 'error' ? '✗' : '…');
      const text = `Last run: ${timeStr} (${statusIcon})`;
      if (dashEl) {
        dashEl.textContent = text;
        dashEl.title = `${job.summary || ''} (${job.started_iso})`;
      }
      if (pillEl) {
        pillEl.textContent = `Last run: ${timeStr} • ${job.summary || job.status}`;
        pillEl.title = `${job.tool_name} on ${job.started_iso}`;
      }
    } else {
      if (dashEl) dashEl.textContent = 'Last run: Never';
      if (pillEl) pillEl.textContent = 'Last run: Never';
    }
  });
}

// ----------------- Duplicate Studio -----------------
function initDuplicates() {
  document.getElementById('btn-scan-duplicates').addEventListener('click', () => startDuplicateScan(false));
  document.getElementById('btn-full-scan-duplicates').addEventListener('click', () => {
    if (!confirm('Refresh the library indexes used by Duplicate Studio, Album Genres, Genre Collapser, and Release Dates? This scans local metadata and refreshes Plex genre and track data.')) return;
    startGlobalLibraryScan(true);
  });

  document.getElementById('dup-filter').addEventListener('change', renderDuplicates);
  document.getElementById('dup-search').addEventListener('input', renderDuplicates);
}

async function startDuplicateScan() {
  try {
    const response = await fetch('/api/duplicates/scan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ debug: debugLoggingEnabled() })
    });
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(data.error || 'Could not start duplicate scan');
    duplicateGroupsData = [];
    document.getElementById('dup-groups-counter').textContent = 'Incremental scan running…';
    document.getElementById('duplicate-groups-container').innerHTML =
      '<div class="empty-state">Scanning current audio metadata…</div>';
    document.getElementById('btn-scan-duplicates').disabled = true;
    document.getElementById('btn-full-scan-duplicates').disabled = true;
    showToast('Incremental duplicate scan started', 'info');
    activeTaskId = data.task_id;
  } catch (error) {
    showToast(error.message, 'error');
  }
}

function startGlobalLibraryScan(alreadyConfirmed = false) {
  if (!alreadyConfirmed && !confirm('Run a global full scan? This refreshes local audio and album metadata, Plex genre and track catalogs, and the Release Dates audit.')) return;
  startGlobalLibraryScanJob();
}

async function startGlobalLibraryScanJob(incremental = false) {
  const button = document.getElementById('global-library-scan-btn');
  const duplicateButton = document.getElementById('btn-full-scan-duplicates');
  button.disabled = true;
  duplicateButton.disabled = true;
  document.getElementById('btn-scan-duplicates').disabled = true;
  try {
    const response = await fetch('/api/library/full-scan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ incremental, debug: debugLoggingEnabled() })
    });
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(data.error || 'Could not start global library scan');
    globalLibraryScanRunning = true;
    duplicateGroupsData = [];
    document.getElementById('dup-groups-counter').textContent = 'Library scan running…';
    document.getElementById('duplicate-groups-container').innerHTML =
      '<div class="empty-state">Refreshing shared library indexes…</div>';
    activeTaskId = data.task_id;
    showToast(incremental ? 'Incremental scan started' : 'Full scan started', 'info');
  } catch (error) {
    button.disabled = false;
    duplicateButton.disabled = false;
    document.getElementById('btn-scan-duplicates').disabled = false;
    showToast(error.message, 'error');
  }
}

async function loadDuplicateGroups() {
  const container = document.getElementById('duplicate-groups-container');
  if (globalLibraryScanRunning) {
    container.innerHTML = '<div class="empty-state">Global library scan is rebuilding comparison data…</div>';
    return;
  }
  container.innerHTML = '<div class="empty-state">Loading duplicate candidate groups from cache...</div>';
  try {
    const res = await fetch('/api/duplicates/groups');
    const data = await res.json();
    duplicateGroupsData = data.groups || [];
    document.getElementById('dup-badge').textContent = data.pending_groups || 0;
    renderDuplicates();
  } catch (e) {
    container.innerHTML = `<div class="empty-state">Error loading groups: ${e.message}</div>`;
  }
}

function renderDuplicates() {
  document.getElementById('dup-badge').textContent = duplicateGroupsData.filter(group => !group.is_remembered).length;
  const filter = document.getElementById('dup-filter').value;
  const search = document.getElementById('dup-search').value.toLowerCase().trim();
  const container = document.getElementById('duplicate-groups-container');
  const counter = document.getElementById('dup-groups-counter');

  let filtered = duplicateGroupsData.filter(g => {
    if (filter === 'pending' && g.is_remembered) return false;
    if (filter === 'remembered' && !g.is_remembered) return false;
    if (filter === 'format-diff') {
      const exts = new Set(g.tracks.map(t => t.extension));
      if (exts.size <= 1) return false;
    }
    if (search) {
      const matchArtist = g.artist.toLowerCase().includes(search);
      const matchTitle = g.title.toLowerCase().includes(search);
      if (!matchArtist && !matchTitle) return false;
    }
    return true;
  });

  counter.textContent = `Showing ${filtered.length} of ${duplicateGroupsData.length} groups`;

  if (filtered.length === 0) {
    container.innerHTML = '<div class="empty-state">No duplicate candidate groups matching your filter.</div>';
    return;
  }

  container.innerHTML = '';
  filtered.forEach(group => {
    const card = document.createElement('div');
    card.className = 'dup-group-card';

    const header = document.createElement('div');
    header.className = 'dup-group-header';
    header.innerHTML = `
      <div class="dup-group-title">
        <h4>${escapeHtml(group.artist)} - ${escapeHtml(group.title)}</h4>
        <span>${group.tracks.length} matching copies detected ${group.is_remembered ? '(Remembered: KEEP)' : ''}</span>
      </div>
      <div class="dup-group-actions">
        ${group.is_remembered ? `
          <button class="btn btn-sm btn-ghost" onclick="forgetDuplicateDecision('${group.group_id}')">Revisit Group</button>
        ` : `
          <button class="btn btn-sm btn-secondary" onclick="keepDuplicateGroup('${group.group_id}', '${group.fingerprint}')">Keep All (Remember)</button>
        `}
      </div>
    `;

    const grid = document.createElement('div');
    grid.className = 'dup-tracks-grid';

    group.tracks.forEach((track, idx) => {
      const tcard = document.createElement('div');
      tcard.className = 'track-card';

      const isFlac = track.extension === '.flac';
      const pillClass = isFlac ? 'pill-flac' : 'pill-mp3';
      const formatLabel = track.codec || track.extension.replace('.', '').toUpperCase();

      let specLabel = '';
      if (track.sample_rate) specLabel += `${track.sample_rate / 1000}kHz`;
      if (track.bits) specLabel += ` / ${track.bits}-bit`;
      if (track.bitrate) specLabel += ` / ${Math.round(track.bitrate / 1000)}kbps`;

      tcard.innerHTML = `
        <div class="track-header">
          <div class="track-meta-pills">
            <span class="pill ${pillClass}">${formatLabel}</span>
            ${specLabel ? `<span class="pill pill-specs">${specLabel}</span>` : ''}
          </div>
          <span class="counter">#${idx + 1}</span>
        </div>
        <div class="track-details">
          <div><strong>Album:</strong> ${escapeHtml(track.album || 'Unknown Album')}</div>
          <div><strong>Duration:</strong> ${formatTime(track.duration)} (${track.duration.toFixed(2)}s)</div>
          <div><strong>Size:</strong> ${track.size_mb} MiB</div>
          <div><strong>Modified:</strong> ${track.modified}</div>
        </div>
        <div class="track-path" title="${escapeHtml(track.path)}">${escapeHtml(track.path)}</div>
        <div class="track-player">
          <audio controls preload="none">
            <source src="/api/stream?path=${encodeURIComponent(track.path)}" type="audio/mpeg">
          </audio>
        </div>
        <div class="track-card-footer">
          <button class="btn btn-sm btn-danger" data-remove-track>
            Delete File #${idx + 1}
          </button>
        </div>
      `;
      tcard.querySelector('[data-remove-track]').onclick = () => deleteDuplicateTrack(track.path, group.group_id);
      grid.appendChild(tcard);
    });

    card.appendChild(header);
    card.appendChild(grid);
    container.appendChild(card);
  });
}

async function keepDuplicateGroup(groupId, fingerprint) {
  try {
    const res = await fetch('/api/duplicates/keep', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ group_id: groupId, fingerprint })
    });
    const data = await res.json();
    if (data.ok) {
      showToast('Decision saved: Keeping files in group', 'success');
      const g = duplicateGroupsData.find(x => x.group_id === groupId);
      if (g) g.is_remembered = true;
      renderDuplicates();
    }
  } catch (e) {
    showToast('Failed to save decision', 'error');
  }
}

async function forgetDuplicateDecision(groupId) {
  try {
    const res = await fetch('/api/duplicates/forget', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ group_id: groupId })
    });
    const data = await res.json();
    if (data.ok) {
      showToast('Remembered decision cleared', 'info');
      const g = duplicateGroupsData.find(x => x.group_id === groupId);
      if (g) g.is_remembered = false;
      renderDuplicates();
    }
  } catch (e) {
    showToast('Failed to clear decision', 'error');
  }
}

async function deleteDuplicateTrack(filePath, groupId) {
  if (!await confirmRemoval('this duplicate', [filePath])) return;
  try {
    const res = await fetch('/api/duplicates/delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: filePath, confirmed:true, recycle:!!config.recycle, group_id:groupId, fingerprint:duplicateGroupsData.find(g => g.group_id === groupId)?.fingerprint })
    });
    const data = await res.json();
    if (data.ok) {
      audioIdFileListLoaded = false;
      showToast('File removed', 'success');
      await loadDuplicateGroups();
      loadSystemStatus();
    } else {
      showToast(`Delete failed: ${data.error}`, 'error');
    }
  } catch (e) {
    showToast('Delete request failed', 'error');
  }
}

// ----------------- Album Genres -----------------
function initAlbumGenres() {
  document.getElementById('btn-refresh-albums').addEventListener('click', loadAlbumGenreAlbums);
  document.getElementById('album-genre-search').addEventListener('input', renderAlbumGenreChoices);
  ['album-genre-select', 'album-genre-done-select'].forEach(id => {
    document.getElementById(id).addEventListener('change', event => {
      albumGenreSelectedPath = event.target.value;
      const otherId = id === 'album-genre-select' ? 'album-genre-done-select' : 'album-genre-select';
      document.getElementById(otherId).value = '';
      showSelectedAlbumGenres();
    });
  });
  document.getElementById('album-track-select').addEventListener('change', setAlbumTrackSource);
  document.getElementById('btn-apply-album-genres').addEventListener('click', applySelectedAlbumGenres);
  document.getElementById('btn-manage-genre-values').addEventListener('click', () => {
    const panel = document.getElementById('genre-value-manager');
    panel.hidden = !panel.hidden;
    document.getElementById('btn-manage-genre-values').setAttribute('aria-expanded', String(!panel.hidden));
    if (!panel.hidden) loadSavedGenreValues();
  });
  document.getElementById('genre-value-field').addEventListener('change', renderGenreValueManager);
  document.getElementById('genre-value-existing').addEventListener('change', () => {
    const selected = document.getElementById('genre-value-existing').value;
    document.getElementById('genre-value-edit').value = selected;
    updateGenreValueManagerButtons();
  });
  document.getElementById('genre-value-edit').addEventListener('input', updateGenreValueManagerButtons);
  document.getElementById('btn-rename-genre-value').addEventListener('click', renameGenreValue);
  document.getElementById('btn-delete-genre-value').addEventListener('click', deleteGenreValue);
  const fields = [
    { key: 'primary', input: 'album-genre-primary', select: 'album-genre-primary-saved' },
    { key: 'subgenre', input: 'album-genre-subgenre', select: 'album-genre-subgenre-saved' },
    { key: 'style', input: 'album-genre-style', select: 'album-genre-style-saved' },
  ];
  fields.forEach(({ key, input, select }) => {
    document.getElementById(input).addEventListener('blur', () => saveGenreValueFromField(key, input));
    document.getElementById(select).addEventListener('change', event => {
      if (event.target.value) document.getElementById(input).value = event.target.value;
      event.target.value = '';
    });
  });
  document.getElementById('album-genre-artist-wide').addEventListener('change', updateAlbumGenreScope);
  loadSavedGenreValues();
}

async function saveGenreValueFromField(field, inputId) {
  const value = document.getElementById(inputId).value.trim();
  if (!value || (savedGenreValues[field] || []).includes(value)) return;
  try {
    const response = await fetch('/api/album-genres/values/save', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ field, value }),
    });
    const result = await response.json();
    if (!response.ok || !result.ok) throw new Error(result.error || `HTTP ${response.status}`);
    savedGenreValues = result.values || savedGenreValues;
    renderGenreValueSuggestions();
    renderGenreValueManager();
    if (result.added) showToast(`Saved ${value} as a ${field} suggestion.`, 'success');
  } catch (error) {
    showToast(`Could not save ${field} suggestion: ${error.message}`, 'error');
  }
}

async function loadSavedGenreValues() {
  try {
    const response = await fetch('/api/album-genres/values');
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    savedGenreValues = data.values || { primary: [], subgenre: [], style: [] };
    renderGenreValueSuggestions();
    renderGenreValueManager();
  } catch (error) {
    console.error('Could not load saved genre values:', error);
    document.getElementById('album-genre-feedback').textContent = `Saved genre suggestions could not load: ${error.message}`;
  }
}

function renderGenreValueSuggestions() {
  const fields = {
    primary: 'album-genre-primary-saved',
    subgenre: 'album-genre-subgenre-saved',
    style: 'album-genre-style-saved',
  };
  const placeholders = {
    primary: 'Choose a saved primary genre…',
    subgenre: 'Choose a saved subgenre…',
    style: 'Choose a saved style…',
  };
  Object.entries(fields).forEach(([field, listId]) => {
    const values = [...(savedGenreValues[field] || [])].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' }));
    document.getElementById(listId).innerHTML = `<option value="">${placeholders[field]}</option>` +
      values.map(value => `<option value="${escapeHtml(value)}">${escapeHtml(value)}</option>`).join('');
  });
}

function renderGenreValueManager() {
  const field = document.getElementById('genre-value-field').value;
  const select = document.getElementById('genre-value-existing');
  const prior = select.value;
  const values = [...(savedGenreValues[field] || [])].sort((a, b) => a.localeCompare(b, undefined, { sensitivity: 'base' }));
  select.innerHTML = '<option value="">Choose a saved value…</option>' + values
    .map(value => `<option value="${escapeHtml(value)}">${escapeHtml(value)}</option>`).join('');
  if (values.includes(prior)) select.value = prior;
  document.getElementById('genre-value-edit').value = select.value || '';
  updateGenreValueManagerButtons();
}

function updateGenreValueManagerButtons() {
  const selected = document.getElementById('genre-value-existing').value;
  const replacement = document.getElementById('genre-value-edit').value.trim();
  document.getElementById('btn-rename-genre-value').disabled = !selected || !replacement || replacement === selected;
  document.getElementById('btn-delete-genre-value').disabled = !selected;
}

async function renameGenreValue() {
  await changeGenreValue('/api/album-genres/values/rename', {
    field: document.getElementById('genre-value-field').value,
    old_value: document.getElementById('genre-value-existing').value,
    new_value: document.getElementById('genre-value-edit').value.trim(),
  }, 'Saved genre value renamed.');
}

async function deleteGenreValue() {
  const value = document.getElementById('genre-value-existing').value;
  if (!value || !confirm(`Remove “${value}” from saved suggestions?`)) return;
  await changeGenreValue('/api/album-genres/values/delete', {
    field: document.getElementById('genre-value-field').value, value,
  }, 'Saved genre value removed.');
}

async function changeGenreValue(url, body, successMessage) {
  try {
    const response = await fetch(url, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
    const result = await response.json();
    if (!response.ok || !result.ok) throw new Error(result.error || `HTTP ${response.status}`);
    await loadSavedGenreValues();
    showToast(successMessage, 'success');
  } catch (error) {
    showToast(`Could not update saved genre values: ${error.message}`, 'error');
  }
}

async function loadAlbumGenreAlbums() {
  if (albumGenreScanInProgress) return;
  albumGenreScanInProgress = true;
  const select = document.getElementById('album-genre-select');
  document.getElementById('album-genre-count').textContent = 'Starting album scan…';
  document.getElementById('album-genre-select').innerHTML = '<option value="">Scanning album folders…</option>';
  document.getElementById('album-genre-done-select').innerHTML = '<option value="">Scanning album folders…</option>';
  updateAlbumGenreScanToast({ progress: 0, message: 'Starting scan…' });
  try {
    const response = await fetch('/api/album-genres/scan', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ debug: debugLoggingEnabled() })
    });
    const data = await response.json();
    if (!response.ok || !data.ok || !data.task_id) throw new Error(data.error || `HTTP ${response.status}`);
    activeTaskId = data.task_id;
    showToast('Album scan started', 'info');
  } catch (error) {
    albumGenreScanInProgress = false;
    removeAlbumGenreScanToast();
    const detail = location.protocol === 'file:'
      ? 'This page was opened as a local file. Start the toolkit with ./launch.sh and open http://127.0.0.1:8484.'
      : error.message;
    document.getElementById('album-genre-count').textContent = `Could not load albums: ${detail}`;
    select.innerHTML = `<option value="">${escapeHtml(detail)}</option>`;
    document.getElementById('album-genre-done-select').innerHTML = `<option value="">${escapeHtml(detail)}</option>`;
    showToast(`Album scan could not start: ${detail}`, 'error');
  }
}

async function loadAlbumGenreCache() {
  const select = document.getElementById('album-genre-select');
  document.getElementById('album-genre-count').textContent = 'Loading saved album list…';
  try {
    const response = await fetch('/api/album-genres/albums');
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    if (!data.has_cache) {
      await loadAlbumGenreAlbums();
      return;
    }
    albumGenreAlbums = data.albums || [];
    albumGenreScanLoaded = true;
    renderAlbumGenreChoices();
    document.getElementById('album-genre-feedback').textContent = data.last_scan
      ? `Showing saved scan from ${data.last_scan}. Use Incremental scan to find new or changed albums.`
      : 'Showing the saved album list.';
  } catch (error) {
    const detail = location.protocol === 'file:'
      ? 'This page was opened as a local file. Start the toolkit with ./launch.sh and open http://127.0.0.1:8484.'
      : error.message;
    albumGenreScanLoaded = false;
    document.getElementById('album-genre-count').textContent = `Could not load saved albums: ${detail}`;
    select.innerHTML = `<option value="">${escapeHtml(detail)}</option>`;
    document.getElementById('album-genre-done-select').innerHTML = `<option value="">${escapeHtml(detail)}</option>`;
    showToast(`Could not load saved album list: ${detail}`, 'error');
  }
}

function renderAlbumGenreChoices() {
  albumGenreScanLoaded = true;
  const select = document.getElementById('album-genre-select');
  const doneSelect = document.getElementById('album-genre-done-select');
  const filter = document.getElementById('album-genre-search').value.trim().toLocaleLowerCase();
  const visible = albumGenreAlbums.filter(album => album.relative_path.toLocaleLowerCase().includes(filter));
  select.innerHTML = '<option value="">Choose an album…</option>' + visible.filter(album => !album.done).map(album =>
    `<option value="${escapeHtml(album.path)}">${escapeHtml(album.relative_path)} (${album.track_count} tracks)</option>`
  ).join('');
  doneSelect.innerHTML = '<option value="">Completed albums · reopen to adjust</option>' + visible.filter(album => album.done).map(album =>
    `<option value="${escapeHtml(album.path)}">${escapeHtml(album.relative_path)} (${album.track_count} tracks)</option>`
  ).join('');
  const pendingCount = albumGenreAlbums.filter(album => !album.done).length;
  const doneCount = albumGenreAlbums.filter(album => album.done).length;
  document.getElementById('album-genre-count').textContent = `${albumGenreAlbums.length} albums total · ${pendingCount} to do · ${doneCount} done`;
  if (visible.some(album => album.path === albumGenreSelectedPath)) {
    (visible.find(album => album.path === albumGenreSelectedPath)?.done ? doneSelect : select).value = albumGenreSelectedPath;
  }
  showSelectedAlbumGenres();
}

function showSelectedAlbumGenres() {
  const album = albumGenreAlbums.find(item => item.path === albumGenreSelectedPath);
  const button = document.getElementById('btn-apply-album-genres');
  const rymPanel = document.getElementById('album-rym-panel');
  button.disabled = !album;
  const current = document.getElementById('album-genre-current');
  if (!album) {
    current.textContent = 'Select an album to see its current tags.';
    rymPanel.hidden = true;
    renderAlbumTrackPlayer(null);
    updateAlbumGenreScope();
    return;
  }
  renderAlbumTrackPlayer(album);
  const pathParts = String(album.relative_path || '').split(/[\\/]/).filter(Boolean);
  const artist = album.artist || pathParts.at(-2) || '';
  const title = album.name || pathParts.at(-1) || '';
  const rymTitle = title
    .replace(/^\s*(?:19|20)\d{2}(?=\s|[-–—:.)])/i, '')
    .replace(/^\s*[-–—:.)]+\s*/, '')
    .trim();
  document.getElementById('album-rym-artist').textContent = artist;
  document.getElementById('album-rym-title').textContent = title;
  const artistSlug = rateYourMusicSlug(artist);
  const titleSlug = rateYourMusicSlug(rymTitle);
  const link = document.getElementById('album-rym-link');
  if (artistSlug && titleSlug) {
    link.href = `https://rateyourmusic.com/release/album/${artistSlug}/${titleSlug}/`;
    link.textContent = link.href;
    rymPanel.hidden = false;
  } else {
    rymPanel.hidden = true;
  }
  current.textContent = album.uniform_genres
    ? `Current tags on all ${album.track_count} files: ${(album.genres || []).join(' → ') || '(no genres)'}`
    : 'Current genre tags differ across files in this album.';
  updateAlbumGenreScope();
}

function renderAlbumTrackPlayer(album) {
  const panel = document.getElementById('album-track-player');
  const select = document.getElementById('album-track-select');
  const audio = document.getElementById('album-track-audio');
  const tracks = album?.tracks || [];
  if (!tracks.length) {
    panel.hidden = true;
    audio.pause();
    audio.removeAttribute('src');
    delete audio.dataset.trackPath;
    audio.load();
    select.innerHTML = '';
    return;
  }
  const previousPath = select.value;
  select.innerHTML = tracks.map((track, index) => `<option value="${escapeHtml(track.path)}">${index + 1}. ${escapeHtml(track.name)}</option>`).join('');
  if (tracks.some(track => track.path === previousPath)) select.value = previousPath;
  panel.hidden = false;
  if (audio.dataset.trackPath !== select.value) setAlbumTrackSource();
}

function setAlbumTrackSource() {
  const audio = document.getElementById('album-track-audio');
  const path = document.getElementById('album-track-select').value;
  if (!path) return;
  audio.pause();
  audio.src = `/api/stream?path=${encodeURIComponent(path)}`;
  audio.dataset.trackPath = path;
  audio.load();
}

function updateAlbumGenreScope() {
  const selected = albumGenreAlbums.find(item => item.path === albumGenreSelectedPath);
  const artistWide = document.getElementById('album-genre-artist-wide').checked;
  const button = document.getElementById('btn-apply-album-genres');
  const note = document.getElementById('album-genre-scope-note');
  if (!selected) {
    button.textContent = artistWide ? 'Apply to Artist' : 'Apply to Album';
    note.textContent = artistWide
      ? 'Select one of the artist’s albums first; this will apply the genres across all of that artist’s albums.'
      : 'Choose saved values from the dropdowns or type your own.';
    return;
  }
  const pathParts = String(selected.relative_path || '').split(/[\\/]/).filter(Boolean);
  const artist = selected.artist || pathParts[pathParts.length - 2] || '';
  if (artistWide) {
    const artistAlbums = albumGenreAlbums.filter(item => (item.artist || String(item.relative_path || '').split(/[\\/]/).filter(Boolean).slice(-2, -1)[0]) === artist);
    const tracks = artistAlbums.reduce((total, item) => total + (Number(item.track_count) || 0), 0);
    button.textContent = 'Apply to Entire Artist';
    note.textContent = `Will update ${artistAlbums.length} album folder(s) and ${tracks} track(s) for ${artist}.`;
  } else {
    button.textContent = 'Apply to Album';
    note.textContent = 'Choose saved values from the dropdowns or type your own.';
  }
}

function rateYourMusicSlug(value) {
  return String(value || '').toLowerCase().normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');
}

async function applySelectedAlbumGenres() {
  const albumDir = albumGenreSelectedPath;
  const genres = ['album-genre-primary', 'album-genre-subgenre', 'album-genre-style']
    .map(id => document.getElementById(id).value.trim()).filter(Boolean);
  if (!albumDir) return;
  if (!genres.length) { showToast('Enter at least one genre value.', 'error'); return; }
  const album = albumGenreAlbums.find(item => item.path === albumDir);
  const artistWide = document.getElementById('album-genre-artist-wide').checked;
  const albumPathParts = String(album?.relative_path || '').split(/[\\/]/).filter(Boolean);
  const artist = album?.artist || albumPathParts[albumPathParts.length - 2] || '';
  const targetAlbums = artistWide
    ? albumGenreAlbums.filter(item => (item.artist || String(item.relative_path || '').split(/[\\/]/).filter(Boolean).slice(-2, -1)[0]) === artist)
    : [album].filter(Boolean);
  const targetTracks = targetAlbums.reduce((total, item) => total + (Number(item.track_count) || 0), 0);
  const targetDescription = artistWide
    ? `all ${targetAlbums.length} album folder(s) by ${artist} (${targetTracks} tracks)`
    : `this album’s ${targetTracks} track(s)`;
  if (!confirm(`Set ${genres.join(' → ')} on ${targetDescription}? Only original genre values will be backed up.`)) return;
  const button = document.getElementById('btn-apply-album-genres');
  const feedback = document.getElementById('album-genre-feedback');
  button.disabled = true;
  feedback.textContent = 'Applying ordered genre tags…';
  try {
    const response = await fetch('/api/album-genres/apply', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        album_dir: albumDir,
        artist_wide: artistWide,
        genres,
        genre_values: {
          primary: document.getElementById('album-genre-primary').value.trim(),
          subgenre: document.getElementById('album-genre-subgenre').value.trim(),
          style: document.getElementById('album-genre-style').value.trim(),
        },
      })
    });
    const result = await response.json();
    if (!response.ok || !result.ok) throw new Error(result.error || `HTTP ${response.status}`);
    await loadSavedGenreValues();
    feedback.textContent = `Updated ${result.updated_files} files${result.updated_albums ? ` across ${result.updated_albums} albums` : ''}. Backup: ${result.backups}`;
    showToast(`Genre tags updated on ${result.updated_files} files${result.updated_albums ? ` across ${result.updated_albums} albums` : ''}.`, 'success');
    albumGenreSelectedPath = albumDir;
    const updatedPaths = new Set(targetAlbums.map(item => item.path));
    albumGenreAlbums.forEach(item => {
      if (!updatedPaths.has(item.path)) return;
      item.done = true;
      item.genres = [...genres];
      item.uniform_genres = true;
    });
    renderAlbumGenreChoices();
    refreshEditedFiles();
    document.getElementById('album-genre-done-select').value = albumDir;
    showSelectedAlbumGenres();
  } catch (error) {
    feedback.textContent = `Could not apply tags: ${error.message}`;
    showToast(`Could not apply album genres: ${error.message}`, 'error');
  } finally {
    button.disabled = !albumGenreSelectedPath;
  }
}

// ----------------- Canonical Release Dates & MBID Unifier -----------------
let releaseDatesData = [];
let releaseDatesScanId = null;
let releaseDatesScanResult = null;

function initReleaseDates() {
  const scanBtn = document.getElementById('btn-scan-releasedates');
  if (scanBtn) scanBtn.addEventListener('click', startReleaseDatesScan);

  const applyAllBtn = document.getElementById('btn-apply-all-releasedates');
  if (applyAllBtn) applyAllBtn.addEventListener('click', applyAllReleaseDates);

  const artistFilter = document.getElementById('rd-filter-artist');
  if (artistFilter) artistFilter.addEventListener('input', () => filterAndRenderReleaseDates());

  const albumFilter = document.getElementById('rd-filter-album');
  if (albumFilter) albumFilter.addEventListener('input', () => filterAndRenderReleaseDates());

  const backupsBtn = document.getElementById('btn-view-rd-backups');
  if (backupsBtn) backupsBtn.addEventListener('click', openReleaseDatesBackupsModal);

  const closeBackupsBtn = document.getElementById('btn-close-rd-backups');
  if (closeBackupsBtn) closeBackupsBtn.addEventListener('click', closeReleaseDatesBackupsModal);

  const dismissBackupsBtn = document.getElementById('btn-dismiss-rd-backups');
  if (dismissBackupsBtn) dismissBackupsBtn.addEventListener('click', closeReleaseDatesBackupsModal);

  const ignoredBtn = document.getElementById('btn-view-rd-ignored');
  if (ignoredBtn) ignoredBtn.addEventListener('click', openReleaseDatesIgnoredModal);
  const closeIgnoredBtn = document.getElementById('btn-close-rd-ignored');
  if (closeIgnoredBtn) closeIgnoredBtn.addEventListener('click', closeReleaseDatesIgnoredModal);
  const dismissIgnoredBtn = document.getElementById('btn-dismiss-rd-ignored');
  if (dismissIgnoredBtn) dismissIgnoredBtn.addEventListener('click', closeReleaseDatesIgnoredModal);

  loadLatestReleaseDatesResults();
}

async function loadLatestReleaseDatesResults() {
  try {
    const res = await fetch('/api/releasedates/results');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    if (data.ok && data.scan?.result) {
      renderReleaseDates(data.scan.result, data.scan.scan_id);
    }
  } catch (e) {
    console.error('Failed to restore Release Dates results:', e);
  }
}

async function startReleaseDatesScan() {
  const provider = document.getElementById('rd-provider-select').value;
  const artist = document.getElementById('rd-filter-artist').value.trim() || null;
  const album = document.getElementById('rd-filter-album').value.trim() || null;

  showToast('Starting canonical release dates & MBID analysis...', 'info');
  try {
    const res = await fetch('/api/releasedates/scan', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        provider,
        artist,
        album,
        resolve: true,
        cross_check_original_dates: document.getElementById('rd-cross-check-dates')?.checked ?? true,
        debug: debugLoggingEnabled()
      })
    });
    const data = await res.json();
    if (data.ok && data.task_id) {
      activeTaskId = data.task_id;
      openTaskModal(data.task_id);
    } else {
      showToast(`Scan start failed: ${data.error || 'Unknown error'}`, 'error');
    }
  } catch (e) {
    showToast(`Error initiating scan: ${e.message}`, 'error');
  }
}

function renderReleaseDates(scanResult, scanId = null) {
  releaseDatesScanResult = scanResult;
  const albums = (scanResult.albums || []).filter(album =>
    album.has_date_mismatch || album.has_split_mbids || album.has_mixed_album_tags || album.has_original_date_mismatch
  );
  releaseDatesData = albums;
  if (scanId) releaseDatesScanId = scanId;

  document.getElementById('rd-stat-scanned').textContent = (scanResult.total_albums || 0).toLocaleString();
  document.getElementById('rd-stat-issues').textContent = albums.length.toLocaleString();
  document.getElementById('rd-stat-dates').textContent = albums.filter(a => a.has_date_mismatch).length.toLocaleString();
  document.getElementById('rd-stat-splits').textContent = albums.filter(a => a.has_split_mbids).length.toLocaleString();

  const applyAllBtn = document.getElementById('btn-apply-all-releasedates');
  if (applyAllBtn) {
    applyAllBtn.disabled = !albums.some(album => album.canonical?.canonical_date);
  }

  filterAndRenderReleaseDates();
}

function filterAndRenderReleaseDates() {
  const artistQuery = (document.getElementById('rd-filter-artist')?.value || '').toLowerCase().trim();
  const albumQuery = (document.getElementById('rd-filter-album')?.value || '').toLowerCase().trim();
  const tbody = document.getElementById('releasedates-tbody');
  const counter = document.getElementById('rd-counter');
  if (!tbody) return;

  const filtered = releaseDatesData.filter(item => {
    if (artistQuery && !item.artist.toLowerCase().includes(artistQuery)) return false;
    if (albumQuery && !item.album.toLowerCase().includes(albumQuery)) return false;
    return true;
  });

  counter.textContent = `Showing ${filtered.length} of ${releaseDatesData.length} issue album(s)`;

  if (filtered.length === 0) {
    tbody.innerHTML = '<tr><td colspan="6" class="empty-state">No albums matching current filters.</td></tr>';
    return;
  }

  tbody.innerHTML = '';
  filtered.forEach(album => {
    const tr = document.createElement('tr');
    tr.id = `rd-row-${encodeURIComponent(album.album_dir).replace(/[^a-zA-Z0-9]/g, '_')}`;

    let badges = [];
    if (album.has_date_mismatch) {
      badges.push('<span class="status-badge mismatch">Remaster Date</span>');
    }
    if (album.has_split_mbids) {
      badges.push(`<span class="status-badge error">Split MBID (${album.album_mbids.length})</span>`);
    }
    if (album.has_mixed_album_tags) {
      badges.push('<span class="status-badge error">Mixed album tags</span>');
    }
    if (!album.has_date_mismatch && !album.has_split_mbids && !album.has_mixed_album_tags) {
      badges.push('<span class="status-badge ok">Clean</span>');
    }

    const canon = album.canonical || {};
    const canonDate = canon.canonical_date || 'No verified studio-album date';
    const canonProvider = canon.provider || 'Unresolved';
    const canonMbid = canon.release_id || '—';

    tr.innerHTML = `
      <td>${badges.join(' ')}</td>
      <td>
        <button type="button" class="rd-path-toggle" aria-expanded="false" title="Click to show the full folder path">
          <strong>${escapeHtml(album.artist)}</strong><br>
          <span style="color:var(--text-secondary);font-size:0.9em;">${escapeHtml(album.album)}</span>
        </button>
      </td>
      <td>
        <span style="color:var(--text-dim);font-size:0.85em;">Current:</span> <strong>${escapeHtml(album.current_date || 'None')}</strong><br>
        <span style="color:var(--accent-gold);font-size:0.85em;">Canonical:</span> <strong style="color:var(--accent-gold)">${escapeHtml(canonDate)}</strong>
        <span style="font-size:0.75em;color:var(--text-dim);">(${escapeHtml(canonProvider)})</span>
      </td>
      <td>
        <code style="font-size:0.8em;word-break:break-all;">${escapeHtml(canonMbid)}</code>
        ${album.has_split_mbids ? `<br><small style="color:var(--accent-red)">Unifies ${album.album_mbids.length} split IDs</small>` : ''}
      </td>
      <td>${album.track_count} tracks</td>
      <td>
        <div style="display:flex;gap:6px;align-items:center;">
          <button class="btn btn-sm btn-gold btn-apply-single" data-album-dir="${escapeHtml(album.album_dir)}" ${album.canonical?.canonical_date ? '' : 'disabled'}>
            Apply Fix
          </button>
          <button class="btn btn-sm btn-secondary btn-restore-single" data-album-dir="${escapeHtml(album.album_dir)}">
            Restore
          </button>
          <button class="btn btn-sm btn-secondary btn-ignore-single" data-album-dir="${escapeHtml(album.album_dir)}">
            Ignore
          </button>
        </div>
      </td>
    `;

    const pathRow = document.createElement('tr');
    pathRow.className = 'rd-path-row';
    const trackPaths = (album.tracks || []).map(track => {
      const filePath = track.path || `${album.album_dir}/${track.filename || ''}`;
      const trackName = track.title || track.filename || filePath.split(/[\\/]/).pop();
      return `<li class="rd-track-path-item"><span class="rd-track-name">${escapeHtml(trackName)}</span><code>${escapeHtml(filePath)}</code></li>`;
    }).join('');
    pathRow.innerHTML = `
      <td colspan="6">
        <div class="rd-path-details">
          <div><strong>Album folder:</strong> <code>${escapeHtml(album.album_dir)}</code></div>
          <div class="rd-track-paths-title"><strong>Tracks and file paths (${(album.tracks || []).length})</strong></div>
          ${trackPaths ? `<ul class="rd-track-path-list">${trackPaths}</ul>` : '<span class="text-muted">Track paths are unavailable for this saved result.</span>'}
        </div>
      </td>`;

    const togglePath = () => {
      const toggle = tr.querySelector('.rd-path-toggle');
      const expanded = toggle.getAttribute('aria-expanded') === 'true';
      toggle.setAttribute('aria-expanded', String(!expanded));
      pathRow.classList.toggle('is-open', !expanded);
    };
    tr.classList.add('rd-result-row');
    tr.addEventListener('click', event => {
      if (event.target.closest('button, a, input, select')) return;
      togglePath();
    });
    tr.querySelector('.rd-path-toggle').addEventListener('click', togglePath);
    tr.querySelector('.btn-apply-single').addEventListener('click', () => applySingleReleaseDate(album));
    tr.querySelector('.btn-restore-single').addEventListener('click', () => restoreSingleAlbum(album.album_dir));
    tr.querySelector('.btn-ignore-single').addEventListener('click', () => ignoreReleaseDateAlbum(album));
    tbody.appendChild(tr);
    tbody.appendChild(pathRow);
  });
}

async function applySingleReleaseDate(album) {
  if (!album.canonical) {
    showToast('No canonical metadata resolved for this album', 'error');
    return;
  }

  showToast(`Applying canonical metadata to ${album.album}...`, 'info');
  try {
    const res = await fetch('/api/releasedates/apply', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        album_dir: album.album_dir,
        canonical: album.canonical,
        artist: album.artist,
        scan_id: releaseDatesScanId,
        auto_refresh_plex: true,
        debug: debugLoggingEnabled()
      })
    });
    const data = await res.json();
    if (data.ok && data.task_id) {
      activeTaskId = data.task_id;
    } else {
      showToast(`Failed: ${data.error || 'Unknown error'}`, 'error');
    }
  } catch (e) {
    showToast(`Error applying metadata: ${e.message}`, 'error');
  }
}

async function applyAllReleaseDates() {
  if (!releaseDatesData.length) {
    showToast('No issue albums available to apply', 'warning');
    return;
  }

  const applyableAlbums = releaseDatesData.filter(album => album.canonical?.canonical_date);
  const count = applyableAlbums.length;
  if (!count) {
    showToast('No albums have a verified studio-album match to apply', 'warning');
    return;
  }
  if (!confirm(`Apply canonical release dates and unified MBIDs to all ${count} detected issue album(s)? Automatic pre-modification backups will be saved.`)) {
    return;
  }

  showToast(`Applying canonical metadata to ${count} album(s)...`, 'info');
  try {
    const res = await fetch('/api/releasedates/apply', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        albums: applyableAlbums,
        scan_id: releaseDatesScanId,
        auto_refresh_plex: true,
        debug: debugLoggingEnabled()
      })
    });
    const data = await res.json();
    if (data.ok && data.task_id) {
      activeTaskId = data.task_id;
    } else {
      showToast(`Apply failed: ${data.error || 'Unknown error'}`, 'error');
    }
  } catch (e) {
    showToast(`Error: ${e.message}`, 'error');
  }
}

async function ignoreReleaseDateAlbum(album) {
  try {
    const res = await fetch('/api/releasedates/ignore', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ album_dir: album.album_dir, artist: album.artist, album: album.album })
    });
    const data = await res.json();
    if (!data.ok) {
      showToast(`Ignore failed: ${data.error || 'Unknown error'}`, 'error');
      return;
    }
    releaseDatesData = releaseDatesData.filter(item => item.album_dir !== album.album_dir);
    if (releaseDatesScanResult) {
      releaseDatesScanResult.albums = releaseDatesData;
      releaseDatesScanResult.problem_count = releaseDatesData.length;
      releaseDatesScanResult.ignored_count = (releaseDatesScanResult.ignored_count || 0) + 1;
    }
    renderReleaseDates(releaseDatesScanResult || { albums: [] }, releaseDatesScanId);
    showToast(`Ignored ${album.artist} — ${album.album}; future scans will skip this folder`, 'success');
  } catch (e) {
    showToast(`Ignore failed: ${e.message}`, 'error');
  }
}

async function openReleaseDatesIgnoredModal() {
  document.getElementById('rd-ignored-modal')?.classList.remove('hidden');
  await loadIgnoredReleaseDateAlbums();
}

function closeReleaseDatesIgnoredModal() {
  document.getElementById('rd-ignored-modal')?.classList.add('hidden');
}

async function loadIgnoredReleaseDateAlbums() {
  const listEl = document.getElementById('rd-ignored-list');
  if (!listEl) return;
  listEl.innerHTML = '<em>Loading ignored folders...</em>';
  try {
    const res = await fetch('/api/releasedates/ignored');
    const data = await res.json();
    const ignored = data.ignored || [];
    const button = document.getElementById('btn-view-rd-ignored');
    if (button) button.textContent = `Ignored (${ignored.length})`;
    if (!ignored.length) {
      listEl.innerHTML = '<p class="text-muted">No ignored release folders.</p>';
      return;
    }
    listEl.innerHTML = '';
    ignored.forEach(album => {
      const item = document.createElement('div');
      item.style.cssText = 'display:flex;justify-content:space-between;align-items:center;gap:12px;padding:10px;border-bottom:1px solid var(--border-color);';
      item.innerHTML = `
        <div><strong>${escapeHtml(album.artist)} — ${escapeHtml(album.album)}</strong><br>
          <code style="font-size:.8em">${escapeHtml(album.album_path)}</code></div>
        <button class="btn btn-sm btn-secondary btn-unignore-release" data-album-dir="${escapeHtml(album.album_path)}">Unignore</button>`;
      item.querySelector('.btn-unignore-release').addEventListener('click', () => unignoreReleaseDateAlbum(album));
      listEl.appendChild(item);
    });
  } catch (e) {
    listEl.innerHTML = `<p class="text-danger">Failed to load ignored folders: ${escapeHtml(e.message)}</p>`;
  }
}

async function unignoreReleaseDateAlbum(album) {
  try {
    const res = await fetch('/api/releasedates/unignore', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ album_dir: album.album_path })
    });
    const data = await res.json();
    if (!data.ok) {
      showToast(`Restore ignore failed: ${data.error || 'Folder was not ignored'}`, 'error');
      return;
    }
    showToast(`Restored ${album.artist} — ${album.album} to future scans`, 'success');
    await loadIgnoredReleaseDateAlbums();
  } catch (e) {
    showToast(`Restore ignore failed: ${e.message}`, 'error');
  }
}

async function openReleaseDatesBackupsModal() {
  const modal = document.getElementById('rd-backups-modal');
  const listEl = document.getElementById('rd-backups-list');
  if (!modal || !listEl) return;

  modal.classList.remove('hidden');
  listEl.innerHTML = '<em>Loading backups...</em>';
  await loadReleaseDatesBackups();
}

function closeReleaseDatesBackupsModal() {
  const modal = document.getElementById('rd-backups-modal');
  if (modal) modal.classList.add('hidden');
}

async function loadReleaseDatesBackups() {
  const listEl = document.getElementById('rd-backups-list');
  if (!listEl) return;

  try {
    const res = await fetch('/api/releasedates/backups');
    const data = await res.json();
    const backups = data.backups || [];

    if (!backups.length) {
      listEl.innerHTML = '<p class="text-muted">No pre-modification backups found yet.</p>';
      return;
    }

    listEl.innerHTML = '';
    backups.forEach(b => {
      const item = document.createElement('div');
      item.style.cssText = 'display:flex;justify-content:space-between;align-items:center;padding:10px;border-bottom:1px solid var(--border-color);';
      const timeStr = b.latest_backup ? new Date(b.latest_backup * 1000).toLocaleString() : 'N/A';
      item.innerHTML = `
        <div>
          <strong>${escapeHtml(b.artist_name)} - ${escapeHtml(b.album_name)}</strong><br>
          <small class="text-muted">${b.file_count} file(s) backed up • ${timeStr} • Status: <span class="status-badge ${b.status === 'APPLIED' ? 'ok' : 'skipped'}">${b.status}</span></small>
        </div>
        <div>
          <button class="btn btn-sm btn-secondary btn-restore-backup" data-album-dir="${escapeHtml(b.album_path)}">
            Restore Backup
          </button>
        </div>
      `;
      item.querySelector('.btn-restore-backup').addEventListener('click', () => restoreSingleAlbum(b.album_path));
      listEl.appendChild(item);
    });
  } catch (e) {
    listEl.innerHTML = `<p class="text-danger">Failed to load backups: ${e.message}</p>`;
  }
}

async function restoreSingleAlbum(albumDir) {
  if (!confirm(`Restore pre-modification tags for this album?`)) return;

  showToast('Restoring pre-modification tags...', 'info');
  try {
    const res = await fetch('/api/releasedates/restore', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ album_dir: albumDir })
    });
    const data = await res.json();
    if (data.ok) {
      showToast(`Successfully restored ${data.restored} file(s)!`, 'success');
      loadReleaseDatesBackups();
    } else {
      showToast(`Restore failed: ${data.error || 'Unknown error'}`, 'error');
    }
  } catch (e) {
    showToast(`Error restoring backup: ${e.message}`, 'error');
  }
}

// ----------------- Orphans & Sidecars -----------------
function initSidecars() {
  document.getElementById('btn-scan-sidecars').addEventListener('click', async () => {
    if (sidecarScanComplete && orphanedSidecarsData.length === 0 && !emptyDirScanComplete) {
      startEmptyFoldersScan();
      return;
    }
    const scanButton = document.getElementById('btn-scan-sidecars');
    try {
      sidecarScanBusy = true;
      scanButton.disabled = true;
      sidecarScanComplete = false;
      emptyDirScanComplete = false;
      emptyDirScanBusy = false;
      orphanedSidecarsData = [];
      emptyDirsData = [];
      renderSidecars();
      document.getElementById('sidecars-counter').textContent = 'Scanning for orphaned sidecars…';
      const res = await fetch('/api/sidecars/scan', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ debug: debugLoggingEnabled() }) });
      const data = await res.json();
      if (res.ok && data.ok) {
        showToast('Sidecar scan started', 'info');
        // Track this task for background progress and result handling without
        // forcing open the task log modal for a potentially long scan.
        activeTaskId = data.task_id;
      } else {
        throw new Error(data.error || 'Could not start sidecar scan');
      }
    } catch (e) {
      sidecarScanBusy = false;
      scanButton.disabled = false;
      showToast(`Scan failed to start: ${e.message}`, 'error');
    }
  });

  document.getElementById('check-all-orphans').addEventListener('change', (e) => {
    const checked = e.target.checked;
    document.querySelectorAll('.orphan-checkbox').forEach(cb => cb.checked = checked);
    updateSidecarActionButtons();
  });

  document.getElementById('btn-toggle-all-orphans').addEventListener('click', () => {
    const master = document.getElementById('check-all-orphans');
    master.checked = !master.checked;
    document.querySelectorAll('.orphan-checkbox').forEach(cb => cb.checked = master.checked);
    updateSidecarActionButtons();
  });

  document.getElementById('btn-delete-selected-orphans').addEventListener('click', deleteSelectedOrphans);
  document.getElementById('btn-delete-empty-dirs').addEventListener('click', deleteEmptyFolders);
}

async function startEmptyFoldersScan() {
  if (emptyDirScanBusy) return;
  emptyDirScanBusy = true;
  emptyDirScanComplete = false;
  emptyDirsData = [];
  renderSidecars();
  document.getElementById('btn-scan-sidecars').disabled = true;
  document.getElementById('sidecars-counter').textContent = 'Checking for empty folders after sidecar cleanup…';
  try {
    const response = await fetch('/api/sidecars/scan-empty-dirs', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ debug: debugLoggingEnabled() })
    });
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(data.error || 'Could not start empty folder scan');
    activeTaskId = data.task_id;
    showToast('Empty folder scan started', 'info');
  } catch (error) {
    emptyDirScanBusy = false;
    document.getElementById('btn-scan-sidecars').disabled = false;
    document.getElementById('sidecars-counter').textContent = `Empty folder scan failed to start: ${error.message}`;
    renderSidecars();
  }
}

function renderSidecars() {
  const tbody = document.getElementById('orphans-tbody');
  const emptyList = document.getElementById('empty-dirs-list');
  const orphanCount = document.getElementById('orphan-count');
  const emptyCount = document.getElementById('empty-dirs-count');

  orphanCount.textContent = orphanedSidecarsData.length;
  emptyCount.textContent = emptyDirsData.length;

  // Orphans
  if (orphanedSidecarsData.length === 0) {
    const message = sidecarScanComplete
      ? 'No orphaned sidecars found. You can scan for empty folders now.'
      : 'Scan sidecars to find orphaned files.';
    tbody.innerHTML = `<tr><td colspan="5" class="empty-state">${message}</td></tr>`;
  } else {
    tbody.innerHTML = '';
    orphanedSidecarsData.forEach(item => {
      const tr = document.createElement('tr');
      const sizeKb = (item.size / 1024).toFixed(1);
      tr.innerHTML = `
        <td><input type="checkbox" class="orphan-checkbox" value="${escapeHtml(item.path)}"></td>
        <td><span class="pill pill-specs">${item.type.toUpperCase()}</span></td>
        <td title="${escapeHtml(item.path)}"><strong>${escapeHtml(item.relative_path)}</strong></td>
        <td>${sizeKb} KB</td>
        <td><span class="status-badge missing">${escapeHtml(item.reason)}</span></td>
      `;
      tbody.appendChild(tr);
    });

    document.querySelectorAll('.orphan-checkbox').forEach(cb => {
      cb.addEventListener('change', updateSidecarActionButtons);
    });
  }

  // Empty dirs
  if (emptyDirsData.length === 0) {
    emptyList.innerHTML = emptyDirScanComplete
      ? '<div class="empty-state">No empty folders found.</div>'
      : '<div class="empty-state">Orphaned sidecars are scanned first. Empty folders are checked after those files are removed.</div>';
  } else {
    emptyList.innerHTML = '';
    emptyDirsData.forEach(dir => {
      const div = document.createElement('div');
      div.className = 'empty-dir-item';
      div.textContent = dir;
      emptyList.appendChild(div);
    });
  }

  updateSidecarActionButtons();
}

function updateSidecarActionButtons() {
  const selectedCount = document.querySelectorAll('.orphan-checkbox:checked').length;
  const btnDeleteOrphans = document.getElementById('btn-delete-selected-orphans');
  const btnDeleteDirs = document.getElementById('btn-delete-empty-dirs');

  btnDeleteOrphans.disabled = selectedCount === 0;
  btnDeleteOrphans.textContent = `Delete Selected Orphans (${selectedCount})`;

  btnDeleteDirs.disabled = !emptyDirScanComplete || emptyDirsData.length === 0 || emptyDirScanBusy;
  btnDeleteDirs.textContent = emptyDirScanBusy
    ? 'Checking Empty Folders…'
    : emptyDirScanComplete
      ? `Prune Empty Folders (${emptyDirsData.length})`
      : 'Prune Empty Folders (after sidecars)';
  const scanButton = document.getElementById('btn-scan-sidecars');
  scanButton.disabled = sidecarScanBusy || emptyDirScanBusy;
  scanButton.innerHTML = `${emptyDirScanBusy
    ? 'Checking Empty Folders…'
    : sidecarScanComplete && orphanedSidecarsData.length === 0 && !emptyDirScanComplete
      ? 'Scan Empty Folders' : 'Scan Sidecars'}`;
}

async function deleteSelectedOrphans() {
  const selected = Array.from(document.querySelectorAll('.orphan-checkbox:checked')).map(cb => cb.value);
  if (!await confirmRemoval(selected.length + ' orphaned files', selected)) return;
  try {
    const res = await fetch('/api/sidecars/delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ paths: selected, confirmed:true, recycle:!!config.recycle })
    });
    const data = await res.json();
    if (!data.ok) throw Error(data.error);
    if (data.errors?.length) showToast(data.errors[0].error, 'error');
    if (data.ok) {
      showToast(`Deleted ${data.deleted.length} orphaned files`, 'success');
      orphanedSidecarsData = orphanedSidecarsData.filter(x => !data.deleted.includes(x.path));
      renderSidecars();
      if (sidecarScanComplete && orphanedSidecarsData.length === 0) {
        document.getElementById('sidecars-counter').textContent = 'All detected orphaned sidecars are removed. Checking for empty folders…';
        startEmptyFoldersScan();
      }
    }
  } catch (e) {
    showToast(e.message, 'error');
  }
}

async function deleteEmptyFolders() {
  const dirs = [...emptyDirsData];
  if (!await confirmRemoval(dirs.length + ' empty folders', dirs, true)) return;
  try {
    const res = await fetch('/api/sidecars/delete_dirs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ dirs, confirmed:true })
    });
    const data = await res.json();
    if (!data.ok) throw Error(data.error);
    if (data.errors?.length) showToast(data.errors[0].error, 'error');
    if (data.ok) {
      showToast(`Removed ${data.deleted.length} empty directories`, 'success');
      emptyDirsData = emptyDirsData.filter(x => !data.deleted.includes(x));
      renderSidecars();
    }
  } catch (e) {
    showToast(e.message, 'error');
  }
}

// ----------------- Plex Sync -----------------
function initPlex() {
  const slider = document.getElementById('plex-minutes-slider');
  slider.addEventListener('input', (e) => {
    document.getElementById('plex-minutes-val').textContent = `${e.target.value} minutes`;
  });

  document.getElementById('btn-plex-refresh-recent').addEventListener('click', async () => {
    const minutes = parseInt(document.getElementById('plex-minutes-slider').value, 10);
    try {
      const res = await fetch('/api/plex/refresh_recent', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ minutes, debug: debugLoggingEnabled() })
      });
      const data = await res.json();
      if (data.ok) {
        showToast(`Incremental Plex scan started (last ${minutes}m)`, 'info');
        activeTaskId = data.task_id;
      }
    } catch (e) {
      showToast('Plex incremental refresh failed to start', 'error');
    }
  });

  document.getElementById('btn-plex-refresh-full').addEventListener('click', async () => {
    if (!confirm('Start full Plex music library scan?')) return;
    try {
      const res = await fetch('/api/plex/refresh_full', { method: 'POST' });
      const data = await res.json();
      if (data.ok) {
        showToast('Full Plex library scan initiated!', 'success');
        document.getElementById('plex-console').textContent += `\n[${new Date().toLocaleTimeString()}] Full library refresh triggered.`;
      } else {
        showToast(`Plex scan error: ${data.error}`, 'error');
      }
    } catch (e) {
      showToast('Plex request failed', 'error');
    }
  });

  document.getElementById('btn-clear-plex-logs').addEventListener('click', () => {
    document.getElementById('plex-console').textContent = '[Plex Console Cleared]';
  });
}

// ----------------- Settings -----------------
async function initSettings() {
  document.getElementById('toggle-token-vis').addEventListener('click', () => {
    const inp = document.getElementById('cfg-plex-token');
    inp.type = inp.type === 'password' ? 'text' : 'password';
  });

  document.getElementById('toggle-acoustid-vis').addEventListener('click', () => {
    const inp = document.getElementById('cfg-acoustid-key');
    inp.type = inp.type === 'password' ? 'text' : 'password';
  });

  document.getElementById('btn-test-plex-conn').addEventListener('click', testPlexConnection);
  document.getElementById('btn-save-settings').addEventListener('click', saveSettings);

  // Load current config
  try {
    const res = await fetch('/api/config');
    const cfg = await res.json();

    document.getElementById('cfg-music-dir').value = cfg.music_dir || '/data/media/music';
    document.getElementById('cfg-host-root').value = cfg.plex?.host_root || '/data/media/music/';
    document.getElementById('cfg-duplicate-archive').value = cfg.plex?.duplicate_archive || '';
    document.getElementById('cfg-plex-root').value = cfg.plex?.plex_root || '/data/media/music/';
    document.getElementById('cfg-plex-url').value = cfg.plex?.url || '';
    document.getElementById('cfg-plex-token').value = cfg.plex?.token || '';
    document.getElementById('cfg-plex-section').value = cfg.plex?.section_id || 5;
    document.getElementById('cfg-acoustid-key').value = cfg.acoustid?.api_key || '';
    document.getElementById('cfg-acoustid-user-key').value = cfg.acoustid?.user_key || '';

    loadSavedFields(cfg);
    renderUiLayoutControls(cfg.ui_customization || {});
    applyUiCustomization(cfg.ui_customization || {});

    document.getElementById('plex-display-url').textContent = cfg.plex?.url || '—';
    document.getElementById('plex-display-section').textContent = cfg.plex?.section_id || '5';

    if (cfg.duplicates) {
      document.getElementById('cfg-artist-thresh').value = cfg.duplicates.artist_threshold || 0.78;
      document.getElementById('cfg-title-thresh').value = cfg.duplicates.title_threshold || 0.90;
      document.getElementById('cfg-dur-tol').value = cfg.duplicates.duration_tolerance || 10.0;
      document.getElementById('cfg-size-tol').value = cfg.duplicates.flac_size_tolerance_mb || 5.0;
    }
  } catch (e) {
    console.error('Failed to load settings:', e);
  }
}

function renderUiLayoutControls(saved) {
  const sidebar = saved.sidebar || {};
  const dashboard = saved.dashboard || {};
  const render = (containerId, items, values) => {
    const container = document.getElementById(containerId);
    container.replaceChildren();
    for (const [key, label] of items) {
      const row = document.createElement('label');
      row.className = 'layout-option';
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.dataset.layoutKey = key;
      input.checked = values[key] !== false;
      const text = document.createElement('span');
      text.textContent = label;
      row.append(input, text);
      container.appendChild(row);
    }
  };
  render('ui-sidebar-options', uiSidebarItems, sidebar);
  render('ui-dashboard-options', uiDashboardItems, dashboard);
}

function readUiLayoutControls() {
  const read = containerId => Object.fromEntries(
    [...document.querySelectorAll('#' + containerId + ' input[data-layout-key]')]
      .map(input => [input.dataset.layoutKey, input.checked])
  );
  return { sidebar: read('ui-sidebar-options'), dashboard: read('ui-dashboard-options') };
}

function applyUiCustomization(layout) {
  const sidebar = layout.sidebar || {};
  const dashboard = layout.dashboard || {};
  document.querySelectorAll('[data-customize-sidebar]').forEach(item => {
    item.classList.toggle('custom-layout-hidden', sidebar[item.dataset.customizeSidebar] === false);
  });
  document.querySelectorAll('[data-dashboard-tool]').forEach(item => {
    item.classList.toggle('custom-layout-hidden', dashboard[item.dataset.dashboardTool] === false);
  });

}

function applyUiLayoutFromControls() {
  applyUiCustomization(readUiLayoutControls());
}

async function saveUiLayout() {
  const status = document.getElementById('layout-save-status');
  const layout = readUiLayoutControls();
  try {
    const response = await fetch('/api/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ui_customization: layout })
    });
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error(data.error || 'Could not save layout');
    applyUiCustomization(layout);
    status.textContent = 'Layout saved';
    setTimeout(() => { status.textContent = ''; }, 3000);
  } catch (error) {
    status.textContent = error.message;
  }
}

async function testPlexConnection() {
  const url = document.getElementById('cfg-plex-url').value.trim();
  const token = document.getElementById('cfg-plex-token').value.trim();
  const box = document.getElementById('plex-test-results');

  box.className = 'test-result-box';
  box.textContent = 'Connecting to Plex...';
  box.classList.remove('hidden');

  try {
    const res = await fetch('/api/plex/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, token })
    });
    const data = await res.json();
    if (data.ok) {
      box.className = 'test-result-box success';
      let secText = (data.sections || []).map(s => `• Section ${s.id}: "${s.title}" (${s.type})`).join('\n');
      box.innerHTML = `<strong>✓ Connection Successful!</strong><br><pre style="margin-top:6px;font-family:monospace">${escapeHtml(secText) || 'No sections found'}</pre>`;
    } else {
      box.className = 'test-result-box error';
      box.textContent = `✗ Connection Failed: ${data.error}`;
    }
  } catch (e) {
    box.className = 'test-result-box error';
    box.textContent = `✗ Network Error: ${e.message}`;
  }
}

async function saveSettings() {
  const cfg = {
    recycle: document.getElementById('recycle').checked,
    music_dir: document.getElementById('cfg-music-dir').value.trim(),
    plex: {
      url: document.getElementById('cfg-plex-url').value.trim(),
      token: document.getElementById('cfg-plex-token').value.trim(),
      section_id: parseInt(document.getElementById('cfg-plex-section').value, 10),
      host_root: document.getElementById('cfg-host-root').value.trim(),
      duplicate_archive: document.getElementById('cfg-duplicate-archive').value.trim(),
      plex_root: document.getElementById('cfg-plex-root').value.trim(),
    },
    acoustid: {
      api_key: document.getElementById('cfg-acoustid-key').value.trim(),
      user_key: document.getElementById('cfg-acoustid-user-key').value.trim(),
    },
    duplicates: {
      artist_threshold: parseFloat(document.getElementById('cfg-artist-thresh').value),
      title_threshold: parseFloat(document.getElementById('cfg-title-thresh').value),
      duration_tolerance: parseFloat(document.getElementById('cfg-dur-tol').value),
      flac_size_tolerance_mb: parseFloat(document.getElementById('cfg-size-tol').value),
    },
    ui_customization: readUiLayoutControls()
  };

  try {
    const res = await fetch('/api/config', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(cfg)
    });
    const data = await res.json();
    if (!data.ok) throw Error(data.error);
    if (data.ok) {
      loadSavedFields(await api('/api/config'));
      showToast('Settings saved successfully!', 'success');
      const msg = document.getElementById('save-status-msg');
      msg.textContent = '✓ Saved';
      setTimeout(() => msg.textContent = '', 3000);
      loadSystemStatus();
    }
  } catch (e) {
    showToast(e.message, 'error');
  }
}

// ----------------- Helpers -----------------
function escapeHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

function formatTime(seconds) {
  if (!seconds || isNaN(seconds)) return '0:00';
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  return `${mins}:${secs.toString().padStart(2, '0')}`;
}

// ----------------- Job History -----------------
function initHistory() {
  document.getElementById('history-filter-tool').addEventListener('change', loadHistory);
  document.getElementById('btn-refresh-history').addEventListener('click', loadHistory);
  document.getElementById('btn-clear-history').addEventListener('click', async () => {
    if (!confirm('Clear all recorded job history?')) return;
    const tool = document.getElementById('history-filter-tool').value;
    try {
      const res = await fetch('/api/history/clear', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ tool: tool === 'all' ? null : tool })
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      showToast('Job history cleared', 'success');
      loadHistory();
      loadSystemStatus();
    } catch (e) { showToast(`Failed to clear history: ${e.message}`, 'error'); }
  });
  document.getElementById('history-tbody').addEventListener('click', async (event) => {
    const cancelButton = event.target.closest('[data-cancel-task-id]');
    if (cancelButton) return cancelTask(cancelButton.dataset.cancelTaskId);
    const button = event.target.closest('[data-job-id]');
    if (button) await showHistoryJob(button.dataset.jobId);
  });
  document.getElementById('schedule-form').addEventListener('submit', createScheduleFromForm);
  document.getElementById('schedules-tbody').addEventListener('click', async (event) => {
    const toggle = event.target.closest('[data-schedule-toggle]');
    const remove = event.target.closest('[data-schedule-delete]');
    if (toggle) await updateSchedule(toggle.dataset.scheduleToggle, 'toggle', { enabled: toggle.dataset.enabled !== 'true' });
    if (event.target.dataset.run) await updateSchedule(event.target.dataset.run,'run');
    if (event.target.dataset.edit) editSchedule(event.target.dataset.edit);
    if (remove && confirm('Delete this schedule?')) await updateSchedule(remove.dataset.scheduleDelete, 'delete');
  });
  loadSchedules();
}

let scheduleNames = {}, savedSchedules = [];

function formatScheduleDate(timestamp) {
  return timestamp ? new Date(timestamp * 1000).toLocaleString() : '—';
}

async function loadSchedules() {
  const tbody = document.getElementById('schedules-tbody');
  if (!tbody) return;
  try {
    const res = await fetch('/api/schedules');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const schedules = data.schedules || [];
    scheduleNames = data.tools;
    savedSchedules = schedules;
    const select = gcElement('schedule-tool');
    if (!select.options.length) for (const [tool, name] of Object.entries(scheduleNames)) select.add(new Option(name,tool));
    if (!schedules.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-state">No recurring scans configured.</td></tr>';
      return;
    }
    tbody.innerHTML = schedules.map(schedule => {
      const last = schedule.last_error || (schedule.last_run ? formatScheduleDate(schedule.last_run) + ' · ' + (schedule.last_status || 'started') : 'Not run yet');
      const status = schedule.enabled ? (schedule.last_error ? 'Retry scheduled' : 'Enabled') : 'Paused';
      return `<tr><td>${escapeHtml(scheduleNames[schedule.tool] || schedule.tool)}${schedule.debug ? ' <span class="status-badge missing">verbose</span>' : ''}</td><td>${schedule.options.cron ? escapeHtml(schedule.options.cron)+" UTC" : "Every "+schedule.interval_minutes/60+"h"}</td><td>${escapeHtml(formatScheduleDate(schedule.next_run))}</td><td title="${escapeHtml(schedule.last_error || '')}">${escapeHtml(last)}</td><td>${escapeHtml(status)}</td><td><button class="btn btn-sm btn-secondary" data-run="${schedule.id}">Run now</button> <button class="btn btn-sm btn-secondary" data-edit="${schedule.id}">Edit</button> <button class="btn btn-sm btn-secondary" data-schedule-toggle="${escapeHtml(schedule.id)}" data-enabled="${schedule.enabled}">${schedule.enabled ? 'Pause' : 'Resume'}</button> <button class="btn btn-sm btn-danger" data-schedule-delete="${escapeHtml(schedule.id)}">Delete</button></td></tr>`;
    }).join('');
  } catch (e) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-state">Could not load schedules: ${escapeHtml(e.message)}</td></tr>`;
  }
}

async function createScheduleFromForm(event) {
  event.preventDefault();
  const hours = el('timing').value === 'cron' ? 1 : Number(document.getElementById('schedule-interval-hours').value);
  const tool = document.getElementById('schedule-tool').value;
  if (el('timing').value === 'cron' && !el('cron').value.trim()) return showToast('Enter a five-field cron expression.', 'error');
  if (!Number.isInteger(hours) || hours < 1 || hours > 720) return showToast('Choose an interval from 1 hour to 30 days.', 'error');
  try {
    const res = await fetch('/api/schedules', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tool, schedule_id:event.target.dataset.id,
        cron:gcElement('timing').value === 'cron' ? gcElement('cron').value : '',
        options:savedSchedules.find(s => s.id === event.target.dataset.id && s.tool === tool)?.options,
        interval_minutes: hours * 60, debug: document.getElementById('schedule-debug').checked })
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
    event.target.reset();
    showToast(`Schedule saved for ${scheduleNames[tool]}.`, 'success');
    loadSchedules();
  } catch (e) { showToast(`Could not create schedule: ${e.message}`, 'error'); }
}

async function updateSchedule(scheduleId, action, extra = {}) {
  try {
    const endpoint = '/api/schedules/' + action;
    const res = await fetch(endpoint, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ schedule_id: scheduleId, ...extra })
    });
    const data = await res.json();
    if (!res.ok || !data.ok) throw new Error(data.error || `HTTP ${res.status}`);
    if (data.task_id) activeTaskId = data.task_id;
    showToast(action === 'run' ? 'Job started.' : action === 'delete' ? 'Schedule deleted.' : (extra.enabled ? 'Schedule resumed.' : 'Schedule paused.'), 'success');
    loadSchedules();
  } catch (e) { showToast(`Could not update schedule: ${e.message}`, 'error'); }
}

async function loadHistory() {
  const tbody = document.getElementById('history-tbody');
  if (!tbody) return;
  const tool = document.getElementById('history-filter-tool').value;
  tbody.innerHTML = '<tr><td colspan="6" class="empty-state">Loading job history...</td></tr>';
  try {
    const query = new URLSearchParams({ limit: '200' });
    if (tool !== 'all') query.set('tool', tool);
    const res = await fetch(`/api/history?${query}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    historyData = data.history || [];
    document.getElementById('history-counter').textContent = `${historyData.length} jobs logged`;
    if (!historyData.length) {
      tbody.innerHTML = '<tr><td colspan="6" class="empty-state">No job history recorded yet.</td></tr>';
      return;
    }
    tbody.innerHTML = historyData.map(job => {
      const duration = job.duration_seconds == null ? '—' : `${job.duration_seconds.toFixed(1)}s`;
      const statusClass = job.status === 'completed' ? 'ok' : (job.status === 'error' ? 'error' : 'missing');
      const cancelButton = job.status === 'running' ? ` <button class="btn btn-sm btn-danger" data-cancel-task-id="${escapeHtml(job.id)}">Cancel</button>` : '';
      return `<tr><td>${escapeHtml(job.started_iso || '')}</td><td>${escapeHtml(job.tool_name)}</td><td>${duration}</td><td><span class="status-badge ${statusClass}">${escapeHtml(job.status)}</span></td><td>${escapeHtml(job.summary || 'No summary')}</td><td><button class="btn btn-sm btn-secondary" data-job-id="${escapeHtml(job.id)}">View log</button>${cancelButton}</td></tr>`;
    }).join('');
  } catch (e) {
    document.getElementById('history-counter').textContent = 'History unavailable';
    tbody.innerHTML = `<tr><td colspan="6" class="empty-state">Could not load job history: ${escapeHtml(e.message)}</td></tr>`;
  }
}

async function showHistoryJob(jobId) {
  try {
    const res = await fetch(`/api/history/${encodeURIComponent(jobId)}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const job = await res.json();
    document.getElementById('modal-task-title').textContent = job.tool_name;
    document.getElementById('modal-progress-bar').style.width = job.status === 'running' ? '50%' : '100%';
    document.getElementById('modal-task-message').textContent = `${job.status} • ${job.summary || ''}`;
    const details = job.details ? `Details:\n${JSON.stringify(job.details, null, 2)}\n\n` : '';
    document.getElementById('modal-console').textContent = details + (job.logs || '[No logs recorded]');
    document.getElementById('task-modal').classList.remove('hidden');
  } catch (e) { showToast(`Could not load job log: ${e.message}`, 'error'); }
}

// Playlist Rating Cleanup
let playlistRatingOptions = [];
let playlistRatingBusy = false;
let playlistRatingPlan = null;
let playlistRatingSettings = { max_stars: 2, enabled_playlist_ids: [] };

function initPlaylistRatingCleanup() {
  document.getElementById('playlist-rating-refresh').addEventListener('click', loadPlaylistRatingCleanup);
  document.getElementById('playlist-rating-preview-button').addEventListener('click', previewPlaylistRatingCleanup);
  document.getElementById('playlist-rating-apply').addEventListener('click', applyPlaylistRatingCleanup);
}

async function playlistRatingRequest(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Plex request failed');
  return data;
}

function playlistRatingSelectedIds() {
  return [...document.querySelectorAll('#playlist-rating-list input:checked')].map(input => input.value);
}

function renderPlaylistRatingOptions() {
  const list = document.getElementById('playlist-rating-list');
  list.replaceChildren();
  for (const playlist of playlistRatingOptions) {
    const label = document.createElement('label');
    label.className = 'playlist-rating-option';
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.value = playlist.id;
    input.checked = playlistRatingSettings.enabled_playlist_ids.includes(playlist.id);
    input.disabled = false;
    input.addEventListener('change', () => {
      playlistRatingPlan = null;
      document.getElementById('playlist-rating-preview').hidden = true;
      document.getElementById('playlist-rating-apply').disabled = true;
    });
    const title = document.createElement('span');
    title.textContent = playlist.title + ' (' + playlist.count + ')';
    label.append(input, title);
    list.appendChild(label);
  }
}

async function loadPlaylistRatingCleanup() {
  if (playlistRatingBusy) return;
  const feedback = document.getElementById('playlist-rating-feedback');
  playlistRatingBusy = true;
  feedback.textContent = 'Loading settings and regular audio playlists…';
  try {
    const [settings, data] = await Promise.all([
      playlistRatingRequest('/api/playlist-rating-cleanup'),
      playlistRatingRequest('/api/playlist-rating-cleanup/playlists')
    ]);
    playlistRatingSettings = settings.settings || playlistRatingSettings;
    playlistRatingSettings.enabled_playlist_ids = (playlistRatingSettings.enabled_playlist_ids || []).map(String);
    playlistRatingOptions = data.playlists;
    document.getElementById('playlist-rating-threshold').value = playlistRatingSettings.max_stars ??
      (playlistRatingSettings.max_rating != null ? Number(playlistRatingSettings.max_rating) / 2 : 2);
    document.getElementById('playlist-rating-count').textContent = playlistRatingOptions.length + ' regular audio playlists';
    renderPlaylistRatingOptions();
    feedback.textContent = 'Choose playlists and preview the tracks at or below the threshold.';
  } catch (error) {
    feedback.textContent = error.message;
  } finally {
    playlistRatingBusy = false;
  }
}

async function savePlaylistRatingSettings() {
  const threshold = Number(document.getElementById('playlist-rating-threshold').value);
  if (!Number.isFinite(threshold) || threshold < 0 || threshold > 5) throw new Error('Enter a star rating from 0 to 5.');
  const settings = { max_stars: threshold, enabled_playlist_ids: playlistRatingSelectedIds() };
  await playlistRatingRequest('/api/playlist-rating-cleanup/settings', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ settings })
  });
  playlistRatingSettings = settings;
  return settings;
}

async function previewPlaylistRatingCleanup() {
  if (playlistRatingBusy) return;
  const feedback = document.getElementById('playlist-rating-feedback');
  playlistRatingBusy = true;
  playlistRatingPlan = null;
  document.getElementById('playlist-rating-apply').disabled = true;
  feedback.textContent = 'Checking selected playlists…';
  try {
    const settings = await savePlaylistRatingSettings();
    const plan = await playlistRatingRequest('/api/playlist-rating-cleanup/preview', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ settings })
    });
    playlistRatingPlan = plan;
    const preview = document.getElementById('playlist-rating-preview');
    preview.replaceChildren();
    const heading = document.createElement('h4');
    heading.textContent = plan.total_matches + ' rated tracks at or below ' + plan.threshold_stars + ' / 5 stars';
    preview.appendChild(heading);
    const note = document.createElement('p');
    note.className = 'text-muted';
    note.textContent = plan.total_unrated + ' unrated tracks will be left in place.';
    preview.appendChild(note);
    const results = document.createElement('div');
    results.className = 'playlist-rating-results';
    for (const playlist of plan.playlists) {
      const group = document.createElement('section');
      const title = document.createElement('h4');
      title.textContent = playlist.title + (playlist.error ? ' · ' + playlist.error : ' · ' + playlist.matches.length + ' matches');
      group.appendChild(title);
      if (playlist.matches?.length) {
        const items = document.createElement('ul');
        for (const track of playlist.matches) {
          const li = document.createElement('li');
          li.textContent = [track.artist, track.title, track.rating + '/5 stars'].filter(Boolean).join(' · ');
          items.appendChild(li);
        }
        group.appendChild(items);
      }
      results.appendChild(group);
    }
    preview.appendChild(results);
    preview.hidden = false;
    document.getElementById('playlist-rating-apply').disabled = !plan.total_matches || plan.playlists.some(p => p.error);
    feedback.textContent = 'Review the list, then remove the previewed tracks if it looks right.';
  } catch (error) {
    feedback.textContent = error.message;
  } finally {
    playlistRatingBusy = false;
  }
}

async function applyPlaylistRatingCleanup() {
  if (playlistRatingBusy || !playlistRatingPlan?.total_matches) return;
  const count = playlistRatingPlan.total_matches;
  if (!confirm('Remove ' + count + ' low-rated track item(s) from the selected Plex playlists?')) return;
  const feedback = document.getElementById('playlist-rating-feedback');
  playlistRatingBusy = true;
  document.getElementById('playlist-rating-apply').disabled = true;
  try {
    const settings = await savePlaylistRatingSettings();
    const started = await playlistRatingRequest('/api/playlist-rating-cleanup/apply', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({
        settings,
        expected: playlistRatingPlan.playlists.flatMap(playlist =>
          (playlist.matches || []).map(track => ({
            playlist_id: playlist.id,
            playlist_item_id: track.playlist_item_id
          })))
      })
    });
    feedback.textContent = 'Starting cleanup…';
    while (true) {
      const task = await playlistRatingRequest('/api/tasks/' + encodeURIComponent(started.task_id));
      feedback.textContent = task.message || 'Cleanup running…';
      if (task.status !== 'running') {
        if (task.status === 'completed') {
          const data = task.data || {};
          feedback.textContent = data.removed + ' playlist items removed.' +
            (data.errors?.length ? ' ' + data.errors.length + ' playlist request(s) failed.' : '');
        } else {
          feedback.textContent = task.error || 'Cleanup did not complete.';
        }
        break;
      }
      await new Promise(resolve => setTimeout(resolve, 1500));
    }
    playlistRatingPlan = null;
  } catch (error) {
    feedback.textContent = error.message;
  } finally {
    playlistRatingBusy = false;
    document.getElementById('playlist-rating-apply').disabled = true;
  }
}

// Playlist Track Moods
let playlistOrganizerPreview = null;
let playlistOrganizerBusy = false;

function initPlaylistOrganizer() {
  document.getElementById('playlist-organizer-refresh').addEventListener('click', loadPlaylistOrganizer);
  document.getElementById('playlist-organizer-preview').addEventListener('click', previewPlaylistOrganizer);
  document.getElementById('playlist-organizer-apply').addEventListener('click', applyPlaylistOrganizerSort);
  document.getElementById('playlist-organizer-action').addEventListener('change', () => {
    const action = document.getElementById('playlist-organizer-action').value;
    document.getElementById('playlist-organizer-sort-fields').hidden = action !== 'sort';
    document.getElementById('playlist-organizer-apply').hidden = !['sort', 'upgrade'].includes(action);
    playlistOrganizerPreview = null;
    document.getElementById('playlist-organizer-apply').disabled = true;
  });
  for (const id of ['playlist-organizer-select', 'playlist-organizer-key', 'playlist-organizer-secondary', 'playlist-organizer-reverse']) {
    document.getElementById(id).addEventListener('change', () => {
      playlistOrganizerPreview = null;
      document.getElementById('playlist-organizer-apply').disabled = true;
      document.getElementById('playlist-organizer-results').replaceChildren();
    });
  }
  loadPlaylistOrganizer();
}

async function playlistOrganizerFetch(url, options = {}) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Playlist Organizer request failed');
  return data;
}

async function loadPlaylistOrganizer() {
  const select = document.getElementById('playlist-organizer-select');
  const feedback = document.getElementById('playlist-organizer-feedback');
  feedback.textContent = 'Loading playlists from Plex…';
  try {
    const data = await playlistOrganizerFetch('/api/playlist-organizer/playlists');
    select.replaceChildren(new Option('Select a playlist', ''));
    for (const playlist of data.playlists) {
      select.add(new Option(`${playlist.title} (${playlist.count}) · ${playlist.type}`, playlist.id));
    }
    document.getElementById('playlist-organizer-count').textContent = `${data.playlists.length} playlists`;
    feedback.textContent = '';
  } catch (error) { feedback.textContent = error.message; }
}

async function previewPlaylistOrganizer() {
  if (playlistOrganizerBusy) return;
  const action = document.getElementById('playlist-organizer-action').value;
  const playlistId = document.getElementById('playlist-organizer-select').value;
  const feedback = document.getElementById('playlist-organizer-feedback');
  if (!playlistId && action !== 'bitrate') { feedback.textContent = 'Select a playlist first.'; return; }
  playlistOrganizerBusy = true;
  document.getElementById('playlist-organizer-preview').disabled = true;
  feedback.textContent = 'Working…';
  try {
    const body = { action, playlist_id: playlistId,
      key: document.getElementById('playlist-organizer-key').value,
      secondary: document.getElementById('playlist-organizer-secondary').value,
      reverse: document.getElementById('playlist-organizer-reverse').checked };
    const data = await playlistOrganizerFetch('/api/playlist-organizer/preview', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
    });
    playlistOrganizerPreview = ['sort', 'upgrade'].includes(action) ? data : null;
    const apply = document.getElementById('playlist-organizer-apply');
    apply.disabled = action === 'sort' ? !data.order || data.order.length < 2
      : action === 'upgrade' ? !data.replacements?.length : true;
    const results = document.getElementById('playlist-organizer-results');
    if (action === 'export') {
      const blob = new Blob([data.content], { type: 'audio/x-mpegurl;charset=utf-8' });
      const link = document.createElement('a'); link.href = URL.createObjectURL(blob); link.download = data.filename;
      link.click(); setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      feedback.textContent = `Downloaded ${data.filename}; skipped ${data.skipped} item(s) without local paths.`;
      results.replaceChildren();
    } else {
      const rows = action === 'sort' ? data.after : action === 'upgrade' ? data.replacements : data.tracks;
      feedback.textContent = action === 'sort' ? `Preview: ${data.after.length} playlist entries in the proposed order.`
        : action === 'upgrade' ? `Found ${data.count} higher quality replacement(s). The best bitrate match is selected for each track.`
          : `Found ${data.count} low bitrate tracks across ${playlistId ? 'the selected playlist' : 'all Plex libraries'}.`;
      const table = document.createElement('table'); table.className = 'data-table';
      const head = document.createElement('thead');
      head.innerHTML = action === 'upgrade' ? '<tr><th>Current track</th><th>Current quality</th><th>Replacement</th><th>Replacement quality</th></tr>' : '<tr><th>Track</th><th>Artist</th><th>Album</th><th>Format</th><th>Bitrate</th></tr>';
      table.append(head);
      const tbody = document.createElement('tbody');
      for (const item of rows.slice(0, 500)) {
        const tr = document.createElement('tr');
        const values = action === 'upgrade'
          ? [`${item.source.artist} — ${item.source.title}`, `${item.source.codec} ${item.source.bitrate || '?'} kbps`, `${item.replacement.artist} — ${item.replacement.title}`, `${item.replacement.codec} ${item.replacement.bitrate || '?'} kbps`]
          : [item.title, item.artist, item.album, item.codec, item.bitrate ? `${item.bitrate} kbps` : ''];
        for (const value of values) {
          const td = document.createElement('td'); td.textContent = value || ''; tr.append(td);
        }
        tbody.append(tr);
      }
      table.append(tbody); results.replaceChildren(table);
      if (rows.length > 500) feedback.textContent += ' Showing the first 500.';
    }
  } catch (error) { playlistOrganizerPreview = null; feedback.textContent = error.message; }
  finally { playlistOrganizerBusy = false; document.getElementById('playlist-organizer-preview').disabled = false; }
}

async function applyPlaylistOrganizerSort() {
  if (!playlistOrganizerPreview || playlistOrganizerBusy) return;
  const upgrading = document.getElementById('playlist-organizer-action').value === 'upgrade';
  if (!confirm(upgrading
    ? `Replace ${playlistOrganizerPreview.count} low quality track(s) in “${playlistOrganizerPreview.title}” with the selected higher bitrate versions?`
    : `Reorder every item in “${playlistOrganizerPreview.title}” using this preview?`)) return;
  playlistOrganizerBusy = true;
  const button = document.getElementById('playlist-organizer-apply'); button.disabled = true;
  try {
    const data = await playlistOrganizerFetch(upgrading ? '/api/playlist-organizer/upgrade' : '/api/playlist-organizer/sort', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(upgrading
        ? { playlist_id: playlistOrganizerPreview.playlist_id, replacements: playlistOrganizerPreview.replacements }
        : { playlist_id: playlistOrganizerPreview.playlist_id, order: playlistOrganizerPreview.order })
    });
    document.getElementById('playlist-organizer-feedback').textContent = upgrading
      ? `Upgraded ${data.count} track(s) in ${data.title}.` : `Sorted ${data.title} (${data.count} items).`;
    document.getElementById('playlist-organizer-results').replaceChildren();
    playlistOrganizerPreview = null;
  } catch (error) { document.getElementById('playlist-organizer-feedback').textContent = error.message; }
  finally { playlistOrganizerBusy = false; }
}

let playlistMoodOptions = [];
let playlistMoodTracks = [];
let playlistMoodBusy = false;
let playlistMoodRequest = 0;

function initPlaylistMoods() {
  const byId = id => document.getElementById('playlist-moods-' + id);
  byId('refresh').addEventListener('click', loadPlaylistMoods);
  byId('select').addEventListener('change', selectPlaylistMoods);
  byId('values').addEventListener('input', updatePlaylistMoodControls);
  byId('apply').addEventListener('click', applyPlaylistMoods);
}

function playlistMoodValues() {
  return document.getElementById('playlist-moods-values').value
    .split(/[,\n]+/).map(v => v.trim()).filter(Boolean);
}

function updatePlaylistMoodControls() {
  const byId = id => document.getElementById('playlist-moods-' + id);
  byId('apply').disabled = playlistMoodBusy || !playlistMoodTracks.length || !playlistMoodValues().length;
  byId('refresh').disabled = playlistMoodBusy;
  byId('select').disabled = playlistMoodBusy;
  byId('values').disabled = playlistMoodBusy;
  byId('mode').disabled = playlistMoodBusy;
}

async function playlistMoodFetch(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Plex request failed');
  return data;
}

async function loadPlaylistMoods() {
  if (playlistMoodBusy) return;
  const byId = id => document.getElementById('playlist-moods-' + id);
  ++playlistMoodRequest;
  playlistMoodBusy = true;
  playlistMoodTracks = [];
  byId('select').replaceChildren(new Option('Select a playlist', ''));
  byId('preview').hidden = true;
  byId('feedback').textContent = 'Loading playlists from Plex…';
  byId('count').textContent = '';
  updatePlaylistMoodControls();
  try {
    const data = await playlistMoodFetch('/api/playlist-moods/playlists');
    playlistMoodOptions = data.playlists;
    for (const p of playlistMoodOptions) {
      byId('select').add(new Option(p.title + ' (' + p.count + ' items)', p.id));
    }
    byId('count').textContent = playlistMoodOptions.length + ' regular audio playlists';
    byId('feedback').textContent = playlistMoodOptions.length ? 'Select a playlist to preview its tracks.' : 'No regular audio playlists found.';
  } catch (error) {
    byId('feedback').textContent = error.message;
  } finally {
    playlistMoodBusy = false;
    updatePlaylistMoodControls();
  }
}

async function selectPlaylistMoods() {
  const byId = id => document.getElementById('playlist-moods-' + id);
  const request = ++playlistMoodRequest;
  const selected = playlistMoodOptions.find(p => p.id === byId('select').value);
  playlistMoodTracks = [];
  byId('preview').hidden = true;
  byId('tracks').replaceChildren();
  byId('values').value = selected ? selected.title : '';
  updatePlaylistMoodControls();
  if (!selected) return;
  byId('feedback').textContent = 'Loading tracks…';
  try {
    const data = await playlistMoodFetch('/api/playlist-moods/tracks?id=' + encodeURIComponent(selected.id));
    if (request !== playlistMoodRequest) return;
    playlistMoodTracks = data.tracks;
    for (const track of playlistMoodTracks) {
      const row = document.createElement('li');
      row.textContent = [track.title, track.artist, track.album].filter(Boolean).join(' · ');
      byId('tracks').appendChild(row);
    }
    byId('preview').hidden = !playlistMoodTracks.length;
    byId('feedback').textContent = playlistMoodTracks.length + ' unique local tracks ready.';
  } catch (error) {
    if (request === playlistMoodRequest) byId('feedback').textContent = error.message;
  } finally {
    if (request === playlistMoodRequest) updatePlaylistMoodControls();
  }
}

async function applyPlaylistMoods() {
  const byId = id => document.getElementById('playlist-moods-' + id);
  const moods = playlistMoodValues();
  const mode = byId('mode').value;
  if (playlistMoodBusy || !playlistMoodTracks.length || !moods.length) return;
  if (!confirm('Apply ' + moods.join(', ') + ' to ' + playlistMoodTracks.length +
      ' tracks? ' + (mode === 'replace' ? 'Existing moods will be replaced.' : 'Existing moods will be kept.'))) return;
  playlistMoodBusy = true;
  updatePlaylistMoodControls();
  try {
    const started = await playlistMoodFetch('/api/playlist-moods/apply', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ playlist_id: byId('select').value, moods, mode })
    });
    while (true) {
      const task = await playlistMoodFetch('/api/tasks/' + encodeURIComponent(started.task_id));
      byId('feedback').textContent = task.message;
      if (task.status !== 'running') {
        const result = task.data;
        if (result) {
          byId('feedback').textContent = 'Updated ' + result.changed + ', unchanged ' + result.skipped +
            ', failed ' + result.errors.length + '. Snapshot: ' + result.backup +
            (result.errors.length ? '. First error: ' + result.errors[0].error : '');
        }
        break;
      }
      await new Promise(resolve => setTimeout(resolve, 1200));
    }
  } catch (error) {
    byId('feedback').textContent = error.message;
  } finally {
    playlistMoodBusy = false;
    updatePlaylistMoodControls();
  }
}

// Plex duplicate album refresh
let plexDupCandidates = [];
let plexDupBusy = false;
let plexDupBlocked = false;

function plexDupEl(id) {
  return document.getElementById('plexdups-' + id);
}

function initPlexDuplicateRefresh() {
  plexDupEl('scan').addEventListener('click', scanPlexDuplicates);
  plexDupEl('all').addEventListener('click', () => {
    const boxes = [...plexDupEl('list').querySelectorAll('input:not(:disabled)')];
    const select = boxes.some(box => !box.checked);
    boxes.forEach(box => { box.checked = select; });
    updatePlexDupControls();
  });
  plexDupEl('list').addEventListener('change', updatePlexDupControls);
  plexDupEl('ignore').addEventListener('click', () => {
    const folders = [...plexDupEl('list').querySelectorAll('input:checked:not(:disabled)')].map(b => b.value);
    if (folders.length) changePlexDupIgnore('ignore', folders);
  });
  plexDupEl('run').addEventListener('click', runPlexDuplicates);
  plexDupEl('recover').addEventListener('click', recoverPlexDuplicate);
}

async function plexDupFetch(path, body) {
  const response = await fetch('/api/plex-duplicate-refresh/' + path, body === undefined ? undefined : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Request failed');
  return data;
}

function updatePlexDupControls() {
  const boxes = [...plexDupEl('list').querySelectorAll('input')];
  const available = boxes.filter(box => box.dataset.unavailable !== 'true');
  plexDupEl('scan').disabled = plexDupBusy || plexDupBlocked;
  plexDupEl('all').disabled = plexDupBusy || plexDupBlocked || !available.length;
  plexDupEl('run').disabled = plexDupBusy || plexDupBlocked || !available.some(box => box.checked);
  boxes.forEach(box => { box.disabled = plexDupBusy || plexDupBlocked || box.dataset.unavailable === 'true'; });
  plexDupEl('ignore').disabled = plexDupEl('run').disabled;
  plexDupEl('ignored').querySelectorAll('button').forEach(b => { b.disabled = plexDupBusy || plexDupBlocked; });
  plexDupEl('recover').disabled = plexDupBusy;
}

function renderPlexDupIgnored(folders) {
  plexDupEl('count').textContent = folders.length;
  const list = plexDupEl('ignored');
  list.replaceChildren();
  for (const folder of folders) {
    const row = document.createElement('div');
    row.className = 'button-row';
    const restore = document.createElement('button');
    restore.className = 'btn btn-secondary';
    restore.textContent = 'Restore';
    restore.addEventListener('click', () => changePlexDupIgnore('restore', [folder]));
    row.append(restore, document.createTextNode(folder));
    list.append(row);
  }
}

async function changePlexDupIgnore(action, folders) {
  if (plexDupBusy || plexDupBlocked) return;
  plexDupBusy = true;
  updatePlexDupControls();
  try {
    const data = await plexDupFetch(action, { folders });
    renderPlexDupIgnored(data.folders);
    if (action === 'ignore') {
      const hidden = new Set(data.folders);
      for (const box of plexDupEl('list').querySelectorAll('input')) {
        if (hidden.has(box.value)) box.closest('label').remove();
      }
      plexDupEl('feedback').textContent = 'Ignored ' + folders.length + ' folder(s). No files moved.';
    } else {
      plexDupEl('feedback').textContent = 'Restored to future scans. Scan again to refresh the list.';
    }
  } catch (error) {
    plexDupEl('feedback').textContent = error.message;
  } finally {
    plexDupBusy = false;
    updatePlexDupControls();
  }
}

async function loadPlexDuplicateStatus() {
  if (plexDupBusy) return;
  try {
    const status = await plexDupFetch('status');
    plexDupBlocked = status.pending || status.busy;
    plexDupEl('recover').hidden = !status.pending || status.busy;
    if (status.busy) plexDupEl('feedback').textContent = 'A duplicate refresh is running.';
    else if (status.pending) plexDupEl('feedback').textContent = 'A folder has a pending recovery record. Recover it before processing more folders.';
    if (!plexDupBlocked) renderPlexDupIgnored((await plexDupFetch('ignored')).folders);
    if (status.busy && currentTab === 'plexdups') setTimeout(loadPlexDuplicateStatus, 3000);
  } catch (error) {
    plexDupEl('feedback').textContent = error.message;
  }
  updatePlexDupControls();
}

async function scanPlexDuplicates() {
  plexDupBusy = true;
  updatePlexDupControls();
  plexDupEl('feedback').textContent = 'Scanning Plex and local folders…';
  plexDupEl('list').replaceChildren();
  plexDupEl('results').textContent = '';
  try {
    const data = await plexDupFetch('scan');
    plexDupCandidates = data.candidates;
    plexDupEl('paths').textContent = 'Music: ' + data.root + ' · Archive: ' + data.archive;
    for (const candidate of plexDupCandidates) {
      const row = document.createElement('label');
      row.className = 'checkbox-label';
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.value = candidate.relative;
      box.dataset.unavailable = String(candidate.archive_exists);
      box.disabled = candidate.archive_exists;
      row.append(box, document.createTextNode(' ' + candidate.relative + ' · ' + candidate.count +
        ' Plex entries' +
        (candidate.matching_folders > 1 ? ' · Check editions: ' + candidate.matching_folders + ' matching folders' : '') +
        (candidate.archive_exists ? ' · archive destination exists' : '')));
      plexDupEl('list').appendChild(row);
    }
    plexDupEl('feedback').textContent = data.duplicate_combinations + ' duplicate artist/album combinations in Plex; ' +
      plexDupCandidates.length + ' matching local folders. Select folders to process.';
  } catch (error) {
    plexDupEl('feedback').textContent = error.message;
  } finally {
    plexDupBusy = false;
    await loadPlexDuplicateStatus();
  }
}

async function runPlexDuplicates() {
  const folders = [...plexDupEl('list').querySelectorAll('input:checked:not(:disabled)')].map(b => b.value);
  if (!folders.length || !confirm('Temporarily move and restore ' + folders.length +
      ' album folder(s)? Plex will scan the entire music section after each move and restore.')) return;
  plexDupBusy = true;
  updatePlexDupControls();
  try {
    const started = await plexDupFetch('run', { folders });
    while (true) {
      const response = await fetch('/api/tasks/' + encodeURIComponent(started.task_id));
      const task = await response.json();
      if (!response.ok) throw new Error(task.error || 'Cannot read job status');
      plexDupEl('feedback').textContent = task.message + ' (' + task.progress + '%)';
      if (task.data?.results) {
        plexDupEl('results').textContent = task.data.results.map(r => r.status.toUpperCase() + ' · ' +
          r.relative + ' · ' + r.message).join('\n');
      }
      if (task.status !== 'running') break;
      await new Promise(resolve => setTimeout(resolve, 1500));
    }
    plexDupEl('list').replaceChildren();
  } catch (error) {
    plexDupEl('feedback').textContent = error.message + ' Check Job History before retrying.';
  } finally {
    plexDupBusy = false;
    await loadPlexDuplicateStatus();
  }
}

async function recoverPlexDuplicate() {
  if (!confirm('Restore the folder recorded in the pending recovery file?')) return;
  plexDupBusy = true;
  updatePlexDupControls();
  try {
    const result = await plexDupFetch('recover', {});
    plexDupEl('feedback').textContent = 'Recovered ' + result.relative + '. Plex scan requested.';
  } catch (error) {
    plexDupEl('feedback').textContent = error.message;
  } finally {
    plexDupBusy = false;
    await loadPlexDuplicateStatus();
  }
}

// Genre Collapser
let gcState = { genres: [], rules: [], warnings: [], synced_at: null, max_outputs: 3 };
let gcSyncTask = null;
let gcRulePage = 0;
let gcTargetCount = 2;
const gcRulePageSize = 50;
const gcSelected = new Set();
const gcElement = id => document.getElementById(id);
const gcKey = value => value.trim().toLocaleLowerCase();

async function gcRequest(path, body) {
  const response = await fetch('/api/genre-collapser' + path, body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Genre request failed');
  return data;
}

function gcFeedback(message) {
  gcElement('gc-feedback').textContent = message;
}

function initGenreCollapser() {
  gcElement('gc-add-target').addEventListener('click', () => {
    gcTargetCount = Math.min(10, gcTargetCount + 1);
    gcRenderTargets(gcTargetCount);
  });
  gcElement('gc-remove-target').addEventListener('click', () => {
    gcTargetCount = Math.max(1, gcTargetCount - 1);
    gcRenderTargets(gcTargetCount);
  });
  const limit = gcElement('gc-limit');
  for (let n = 1; n <= 10; n++) {
    const option = document.createElement('option');
    option.value = n;
    option.textContent = n;
    limit.append(option);
  }
  gcElement('gc-limit-form').addEventListener('submit', async event => {
    event.preventDefault();
    try {
      gcState = await gcRequest('/settings', { max_outputs: Number(limit.value) });
      gcRender();
      gcMappingsChanged();
      gcFeedback('Genre limit saved.');
    } catch (error) {
      limit.value = gcState.max_outputs;
      gcFeedback(error.message);
    }
  });
  gcElement('gc-simplify').addEventListener('click', async () => {
    if (!confirm('Simplify known equivalent labels in all saved mappings?')) return;
    const button = gcElement('gc-simplify');
    button.disabled = true;
    try {
      const result = await gcRequest('/simplify', {});
      gcState = result.state;
      gcRender();
      gcMappingsChanged();
      gcFeedback(result.changed.toLocaleString() + ' mappings simplified.');
    } catch (error) { gcFeedback(error.message); }
    finally { button.disabled = false; }
  });
  gcElement('gc-seed').addEventListener('click', async () => {
    const button = gcElement('gc-seed');
    button.disabled = true;
    try {
      const result = await gcRequest('/seed', {});
      gcState = result.state;
      gcRender();
      gcMappingsChanged();
      gcFeedback(result.added.toLocaleString() + ' starter mappings added. Existing mappings were kept.');
    } catch (error) { gcFeedback(error.message); }
    finally { button.disabled = false; }
  });
  gcElement('gc-rule-search').addEventListener('input', () => { gcRulePage = 0; gcRenderRules(); });
  gcElement('gc-rule-prev').addEventListener('click', () => { gcRulePage--; gcRenderRules(); });
  gcElement('gc-rule-next').addEventListener('click', () => { gcRulePage++; gcRenderRules(); });
  gcElement('gc-sync').addEventListener('click', async () => {
    const button = gcElement('gc-sync');
    button.disabled = true;
    try {
      const task = await gcRequest('/sync', {});
      gcPollSync(task.task_id);
    } catch (error) {
      gcFeedback(error.message);
      button.disabled = false;
    }
  });
  gcElement('gc-search').addEventListener('input', gcRenderCatalog);
  gcElement('gc-filter').addEventListener('change', gcRenderCatalog);
  gcElement('gc-select-visible').addEventListener('click', () => {
    gcVisibleGenres().forEach(genre => gcSelected.add(genre.name));
    gcRenderCatalog();
  });
  gcElement('gc-clear').addEventListener('click', () => {
    gcSelected.clear();
    gcRenderCatalog();
  });
  gcElement('gc-rule-form').addEventListener('submit', async event => {
    event.preventDefault();
    const targets = [...document.querySelectorAll('#gc-target-fields input')].map(input => input.value.trim()).filter(Boolean);
    if (!targets.length || !gcSelected.size) return;
    gcElement('gc-save').disabled = true;
    try {
      if (!await previewMapping([...gcSelected], targets)) return;
      gcState = await gcRequest('/rules', { sources: [...gcSelected], targets });
      gcSelected.clear();
      document.querySelectorAll('#gc-target-fields input').forEach(input => { input.value = ''; });
      gcRender();
      gcMappingsChanged();
      gcFeedback('Mappings saved.');
    } catch (error) { gcFeedback(error.message); }
    finally { gcUpdateSelection(); }
  });
  gcElement('gc-preview').addEventListener('click', async () => {
    const genres = gcElement('gc-preview-input').value.split(/\r?\n/).map(v => v.trim()).filter(Boolean);
    const output = gcElement('gc-preview-result');
    try {
      const result = await gcRequest('/preview', { genres });
      output.textContent = result.genres.length ? result.genres.join('\n') +
        (result.omitted.length ? '\n\nExcluded by limit: ' + result.omitted.join(', ') : '') : 'No genres entered.';
    } catch (error) { output.textContent = error.message; }
    output.hidden = false;
  });
  gcElement('gc-export').addEventListener('click', () => {
    const mapping = gcState.resolved_rules || {};
    const url = URL.createObjectURL(new Blob([JSON.stringify(mapping, null, 2) + '\n'], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = 'genre-collapse-map.json';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
}

async function loadGenreCollapser() {
  try {
    gcState = await gcRequest('');
    gcRender();
    if (!gcSyncTask) {
      const response = await fetch('/api/tasks');
      const tasks = await response.json();
      const running = tasks.find(task => task.id.startsWith('genre-catalog-') && task.status === 'running');
      if (running) gcPollSync(running.id);
    }
  } catch (error) { gcFeedback(error.message); }
}

function gcVisibleGenres() {
  const search = gcKey(gcElement('gc-search').value);
  const filter = gcElement('gc-filter').value;
  const mapped = new Set(gcState.rules.map(rule => gcKey(rule.source)));
  return groupedGenres(gcState.genres).filter(genre => {
    const hasRule = mapped.has(gcKey(genre.name));
    return gcKey(genre.name).includes(search) &&
      (filter === 'all' || (filter === 'mapped' ? hasRule : !hasRule));
  });
}

function gcUpdateSelection() {
  gcElement('gc-selected').textContent = gcSelected.size.toLocaleString() + ' selected';
  gcElement('gc-save').disabled = !gcSelected.size;
  gcElement('gc-clear').disabled = !gcSelected.size;
}

function gcRenderCatalog() {
  const list = gcElement('gc-catalog');
  list.replaceChildren();
  const rules = new Map(gcState.rules.map(rule => [gcKey(rule.source), rule.targets]));
  const genres = gcVisibleGenres();
  const fragment = document.createDocumentFragment();
  for (const genre of genres) {
    const row = document.createElement('label');
    row.className = 'gc-genre-row';
    const check = document.createElement('input');
    check.type = 'checkbox';
    check.checked = gcSelected.has(genre.name);
    check.addEventListener('change', () => {
      if (check.checked) gcSelected.add(genre.name);
      else gcSelected.delete(genre.name);
      gcUpdateSelection();
    });
    const name = document.createElement('span');
    name.textContent = genre.variants.join(" / ") + trackCount(genre.name);
    const detail = document.createElement('small');
    detail.textContent = rules.has(gcKey(genre.name)) ? '→ ' + rules.get(gcKey(genre.name)).join(' / ') : genre.libraries.join(', ');
    row.append(check, name, detail);
    fragment.append(row);
  }
  if (!genres.length) {
    const empty = document.createElement('p');
    empty.className = 'text-muted';
    empty.textContent = gcState.synced_at ? 'No genres match this filter.' : 'Load genres from Plex to begin.';
    fragment.append(empty);
  }
  list.append(fragment);
  gcUpdateSelection();
}

function gcRender() {
  const date = gcState.synced_at ? new Date(gcState.synced_at).toLocaleString() : '';
  gcElement('gc-status').textContent = date ? gcState.genres.length.toLocaleString() + ' genres · ' + date : 'No catalog loaded';
  const warning = gcElement('gc-warnings');
  warning.textContent = gcState.warnings.join(' ');
  warning.hidden = !gcState.warnings.length;
  gcRenderCatalog();
  gcRenderRules();
  renderOverview();
  gcElement('gc-limit').value = gcState.max_outputs;
  gcRenderTargets(gcTargetCount);
  gcElement('gc-export').disabled = !gcState.rules.length;
  gcRenderSuggestions();
}

function gcRenderTargets(limit) {
  const container = gcElement('gc-target-fields');
  const previous = [...container.querySelectorAll('input')].map(input => input.value);
  gcElement('gc-add-target').disabled = limit >= 10;
  gcElement('gc-remove-target').disabled = limit <= 1;
  if (container.children.length === limit) return;
  container.replaceChildren();
  for (let index = 0; index < limit; index++) {
    const label = document.createElement('label');
    label.textContent = index === 0 ? 'Primary genre' : index === 1 ? 'Subgenre' : 'Additional genre ' + index;
    const input = document.createElement('input');
    input.className = 'input-search';
    input.setAttribute('list', index === 0 ? 'gc-target-options' : 'gc-subgenre-options');
    input.maxLength = 200;
    input.required = index === 0;
    input.placeholder = index === 0 ? 'e.g. Hip Hop' : index === 1 ? 'e.g. Rap' : 'Optional';
    input.value = previous[index] || '';
    if (index === 0) input.addEventListener('input', gcRenderSuggestions);
    label.append(input);
    container.append(label);
  }
  gcRenderSuggestions();
}

async function gcPollSync(taskId) {
  if (gcSyncTask) return;
  gcSyncTask = taskId;
  const button = gcElement('gc-sync');
  const progress = gcElement('gc-scan-progress');
  button.disabled = true;
  try {
    while (true) {
      const response = await fetch('/api/tasks/' + encodeURIComponent(taskId));
      if (!response.ok) throw new Error('Genre scan status is unavailable');
      const task = await response.json();
      progress.textContent = task.message;
      if (task.status !== 'running') {
        if (task.status === 'completed') {
          gcSelected.clear();
          await loadGenreCollapser();
          gcFeedback('Plex catalog saved.');
        } else if (task.status === 'error') {
          gcFeedback(task.message);
        }
        break;
      }
      await new Promise(resolve => setTimeout(resolve, 1500));
    }
  } catch (error) { gcFeedback(error.message); }
  finally {
    gcSyncTask = null;
    button.disabled = false;
  }
}

function gcRenderRules() {
  const tbody = gcElement('gc-rules');
  tbody.replaceChildren();
  const query = gcKey(gcElement('gc-rule-search').value);
  const filtered = gcState.rules.filter(rule => gcKey([rule.source, ...rule.targets].join(' ')).includes(query));
  const pages = Math.max(1, Math.ceil(filtered.length / gcRulePageSize));
  gcRulePage = Math.max(0, Math.min(gcRulePage, pages - 1));
  gcElement('gc-rule-count').textContent = filtered.length.toLocaleString() + ' mappings · ' + (gcRulePage + 1) + ' / ' + pages;
  gcElement('gc-rule-prev').disabled = gcRulePage === 0;
  gcElement('gc-rule-next').disabled = gcRulePage >= pages - 1;
  for (const rule of filtered.slice(gcRulePage * gcRulePageSize, (gcRulePage + 1) * gcRulePageSize)) {
    const tr = document.createElement('tr');
    for (const value of [rule.source + trackCount(rule.source), rule.targets.join(' / ')]) {
      const cell = document.createElement('td');
      cell.textContent = value;
      tr.append(cell);
    }
    const cell = document.createElement('td');
    const edit = document.createElement('button');
    edit.type = 'button';
    edit.className = 'btn btn-ghost btn-sm';
    edit.textContent = 'Edit';
    edit.addEventListener('click', () => {
      gcSelected.clear();
      gcSelected.add(rule.source);
      gcRenderCatalog();
      gcTargetCount = Math.max(2, rule.targets.length);
      gcRenderTargets(gcTargetCount);
      document.querySelectorAll('#gc-target-fields input').forEach((input, index) => {
        input.value = rule.targets[index] || '';
      });
      gcRenderSuggestions();
      gcElement('gc-rule-form').scrollIntoView({ behavior: 'smooth', block: 'center' });
      gcElement('gc-target-fields').querySelector('input')?.focus();
    });
    cell.append(edit);
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'btn btn-ghost btn-sm';
    remove.textContent = 'Remove';
    remove.addEventListener('click', async () => {
      remove.disabled = true;
      try {
        if (!await previewMapping([rule.source], [])) { remove.disabled = false; return; }
        gcState = await gcRequest('/delete', { source: rule.source });
        gcRender();
        gcMappingsChanged();
        gcFeedback('Mapping removed.');
      } catch (error) { gcFeedback(error.message); remove.disabled = false; }
    });
    cell.append(remove);
    tr.append(cell);
    tbody.append(tr);
  }
  if (!filtered.length) {
    const tr = document.createElement('tr');
    const cell = document.createElement('td');
    cell.colSpan = 3;
    cell.className = 'empty-state';
    cell.textContent = query ? 'No mappings match your search.' : 'No mappings saved yet.';
    tr.append(cell);
    tbody.append(tr);
  }
}

function gcRenderSuggestions() {
  const primaryList = gcElement('gc-target-options');
  const secondaryList = gcElement('gc-subgenre-options');
  if (!primaryList || !secondaryList) return;
  const primary = gcElement('gc-target-fields').querySelector('input')?.value || '';
  const taxonomy = gcState.taxonomy || [];
  const primaryNames = new Set([...taxonomy.map(t => t.primary), ...gcState.rules.map(r => r.targets[0])]);
  const subgenres = new Set(taxonomy.filter(t => gcKey(t.primary) === gcKey(primary)).flatMap(t => t.subgenres));
  gcState.rules.filter(r => gcKey(r.targets[0]) === gcKey(primary)).forEach(r => r.targets.slice(1).forEach(v => subgenres.add(v)));
  for (const [list, values] of [[primaryList, primaryNames], [secondaryList, subgenres]]) {
    list.replaceChildren();
    for (const value of values) {
      const option = document.createElement('option');
      option.value = value;
      list.append(option);
    }
  }
}

// Track file previews and explicitly confirmed writes
let gcTrackOffset = 0;
let gcTrackTotal = 0;
let gcTrackRows = [];
let gcTrackJob = null;
let gcTrackQueryTimer = null;
const gcTrackSelected = new Map();
const gcTrackDrafts = new Map();
const gcTrackPageSize = 50;
const gcSplitGenres = value => value.split('|').map(v => v.trim()).filter(Boolean);

function initGenreTrackEditor() {
  gcElement('gc-track-scan').addEventListener('click', () => gcStartTrackJob('scan', {}));
  gcElement('gc-track-bulk').addEventListener('click', () => {
    if (confirm('Approve and apply proposals to every eligible track in the loaded Plex catalog? Original genres will be saved for restoration. Files changed outside the editor will be skipped.')) {
      gcStartTrackJob('bulk', {});
    }
  });
  gcElement('gc-track-filter').addEventListener('change', () => {
    gcTrackOffset = 0;
    gcTrackSelected.clear();
    loadGenreTrackPage();
  });
  gcElement('gc-track-search').addEventListener('input', () => {
    clearTimeout(gcTrackQueryTimer);
    gcTrackQueryTimer = setTimeout(() => { gcTrackOffset = 0; loadGenreTrackPage(); }, 250);
  });
  gcElement('gc-track-prev').addEventListener('click', () => {
    gcTrackOffset = Math.max(0, gcTrackOffset - gcTrackPageSize);
    loadGenreTrackPage();
  });
  gcElement('gc-track-next').addEventListener('click', () => {
    gcTrackOffset += gcTrackPageSize;
    loadGenreTrackPage();
  });
  gcElement('gc-track-select').addEventListener('click', () => {
    for (const row of gcTrackRows) {
      if (!row.error && row.status !== 'external_change' && gcTrackGenres(row).join('\0') !== row.current.join('\0') && gcTrackSelected.size < 100) {
        gcTrackSelected.set(row.id, row);
      }
    }
    gcRenderTrackRows();
  });
  gcElement('gc-track-approved').addEventListener('click', () => {
    for (const row of gcTrackRows) {
      if (!row.error && row.status === 'approved' && gcTrackSelected.size < 100) gcTrackSelected.set(row.id, row);
    }
    gcRenderTrackRows();
  });
  gcElement('gc-track-clear').addEventListener('click', () => {
    gcTrackSelected.clear();
    gcTrackDrafts.clear();
    gcRenderTrackRows();
  });
  gcElement('gc-track-approve').addEventListener('click', () => {
    const tracks = [...gcTrackSelected.values()].map(row => ({
      id: row.id, original: row.current, genres: gcTrackGenres(row)
    }));
    if (tracks.length) gcStartTrackJob('approve', { tracks });
  });
  gcElement('gc-track-apply').addEventListener('click', () => {
    const ids = [...gcTrackSelected.keys()];
    if (ids.length && confirm('Write approved genres to ' + ids.length + ' local audio file(s)? Original genres will be saved for restoration.')) {
      gcStartTrackJob('apply', { ids });
    }
  });
  gcElement('gc-track-backups').addEventListener('change', () => {
    gcElement('gc-track-restore').disabled = !gcElement('gc-track-backups').value;
  });
  gcElement('gc-track-restore').addEventListener('click', () => {
    const batch = gcElement('gc-track-backups').value;
    if (batch && confirm('Restore the selected genre backup batch? Tracks whose genres changed again will be skipped.')) {
      gcStartTrackJob('restore', { batch });
    }
  });
}

function gcTrackGenres(row) {
  return gcTrackDrafts.has(row.id) ? gcSplitGenres(gcTrackDrafts.get(row.id)) : row.proposed;
}

async function loadGenreTrackPage() {
  const query = gcElement('gc-track-search').value;
  try {
    const filter = gcElement('gc-track-filter').value;
    const data = await gcRequest('/tracks?q=' + encodeURIComponent(query) + '&offset=' + gcTrackOffset + '&status=' + encodeURIComponent(filter));
    gcTrackRows = data.tracks;
    gcTrackTotal = data.total;
    gcRenderTrackRows();
  } catch (error) { gcElement('gc-track-status').textContent = error.message; }
}

function gcRenderTrackRows() {
  const body = gcElement('gc-track-rows');
  body.replaceChildren();
  for (const row of gcTrackRows) {
    const tr = document.createElement('tr');
    const selectCell = document.createElement('td');
    const check = document.createElement('input');
    check.type = 'checkbox';
    check.disabled = !!row.error || row.status === 'external_change';
    check.checked = gcTrackSelected.has(row.id);
    check.setAttribute('aria-label', 'Select ' + row.title);
    check.addEventListener('change', () => {
      if (check.checked && gcTrackSelected.size >= 100) {
        check.checked = false;
        gcElement('gc-track-status').textContent = 'Select at most 100 tracks per batch.';
        return;
      }
      if (check.checked) gcTrackSelected.set(row.id, row);
      else gcTrackSelected.delete(row.id);
      gcUpdateTrackSelection();
    });
    selectCell.append(check);
    const title = document.createElement('td');
    const name = document.createElement('strong');
    name.textContent = row.title;
    const detail = document.createElement('small');
    const labels = { needs_review: 'Needs review', approved: 'Approved', updated: 'Updated',
      mapping_changed: 'Mapping changed', external_change: 'File changed outside editor', unavailable: 'Unavailable' };
    detail.textContent = row.artist + ' · ' + row.album + ' · ' + (labels[row.status] || row.status);
    detail.title = row.path;
    title.append(name, document.createElement('br'), detail);
    const current = document.createElement('td');
    current.textContent = row.error || row.current.join(' / ') || 'No file genres';
    const proposal = document.createElement('td');
    const input = document.createElement('input');
    input.className = 'input-search';
    input.value = gcTrackDrafts.get(row.id) ?? row.proposed.join(' | ');
    input.disabled = !!row.error;
    input.setAttribute('aria-label', 'Proposed genres for ' + row.title);
    input.addEventListener('input', () => {
      gcTrackDrafts.set(row.id, input.value);
      gcUpdateTrackSelection();
    });
    proposal.append(input);
    if (row.omitted?.length) {
      const omitted = document.createElement('small');
      omitted.textContent = 'Excluded by limit: ' + row.omitted.join(' / ');
      proposal.append(omitted);
    }
    if (row.status === 'external_change') {
      const rebase = document.createElement('button');
      rebase.type = 'button';
      rebase.className = 'btn btn-ghost btn-sm';
      rebase.textContent = 'Use current tags as source';
      rebase.addEventListener('click', () => {
        if (confirm('Use the current file genres as the new mapping source for this track?')) {
          gcStartTrackJob('rebase', { id: row.id });
        }
      });
      proposal.append(rebase);
    }
    tr.append(selectCell, title, current, proposal);
    body.append(tr);
  }
  if (!gcTrackRows.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = 4;
    td.className = 'empty-state';
    td.textContent = gcTrackTotal ? 'No matching tracks.' : 'Load tracks from Plex to begin.';
    tr.append(td);
    body.append(tr);
  }
  const end = Math.min(gcTrackOffset + gcTrackPageSize, gcTrackTotal);
  gcElement('gc-track-count').textContent = gcTrackTotal ? (gcTrackOffset + 1) + '–' + end + ' / ' + gcTrackTotal : '0 tracks';
  gcElement('gc-track-prev').disabled = !gcTrackOffset;
  gcElement('gc-track-next').disabled = end >= gcTrackTotal;
  gcUpdateTrackSelection();
}

function gcUpdateTrackSelection() {
  gcElement('gc-track-selected').textContent = gcTrackSelected.size + ' selected';
  gcElement('gc-track-approve').disabled = !gcTrackSelected.size || !!gcTrackJob;
  const allApproved = [...gcTrackSelected.values()].every(row =>
    row.status === 'approved' && gcTrackGenres(row).join('|') === row.proposed.join('|'));
  gcElement('gc-track-apply').disabled = !gcTrackSelected.size || !allApproved || !!gcTrackJob;
  gcElement('gc-track-clear').disabled = !gcTrackSelected.size;
}

async function loadGenreTrackBackups() {
  try {
    const data = await gcRequest('/backups');
    const select = gcElement('gc-track-backups');
    select.replaceChildren();
    if (!data.backups.length) {
      const option = document.createElement('option');
      option.value = '';
      option.textContent = 'No backups';
      select.append(option);
    }
    for (const batch of data.backups) {
      const option = document.createElement('option');
      option.value = batch.id;
      option.textContent = new Date(batch.created).toLocaleString() + ' · ' + batch.count + ' files';
      select.append(option);
    }
    gcElement('gc-track-restore').disabled = !select.value;
  } catch (error) { gcElement('gc-track-status').textContent = error.message; }
}

async function gcStartTrackJob(action, body) {
  if (gcTrackJob) return;
  const status = gcElement('gc-track-status');
  gcTrackJob = 'starting';
  gcElement('gc-track-scan').disabled = true;
  gcElement('gc-track-bulk').disabled = true;
  gcElement('gc-track-restore').disabled = true;
  gcUpdateTrackSelection();
  try {
    const response = await gcRequest('/tracks/' + action, body);
    gcTrackJob = response.task_id;
    while (true) {
      const res = await fetch('/api/tasks/' + encodeURIComponent(gcTrackJob));
      if (!res.ok) throw new Error('Track job status unavailable');
      const task = await res.json();
      status.textContent = task.message;
      if (task.status !== 'running') {
        if (task.status === 'completed') {
          const errors = (task.data?.results || []).filter(r => r.status === 'error');
          const completed = (task.data?.results || []).filter(r => ['approved', 'applied', 'restored', 'rebased', 'unchanged'].includes(r.status)).length;
          if (action === 'bulk') {
            const counts = task.data.counts;
            status.textContent = counts.applied + ' applied, ' + counts.unchanged + ' unchanged, ' +
              counts.skipped + ' skipped, ' + counts.errors + ' errors.';
          } else {
            status.textContent = action === 'scan'
              ? task.data.local + ' local files available / ' + task.data.count + ' Plex files'
              : completed + ' tracks ' + action + ', ' + errors.length + ' errors.' + (errors.length ? ' ' + errors[0].error : '');
          }
          gcTrackSelected.clear();
          gcTrackDrafts.clear();
          gcTrackOffset = 0;
          await loadGenreTrackPage();
          if (['apply','bulk','restore'].includes(action)) refreshEditedFiles();
          renderOverview();
        }
        break;
      }
      await new Promise(resolve => setTimeout(resolve, 1500));
    }
  } catch (error) { status.textContent = error.message; }
  finally {
    gcTrackJob = null;
    gcElement('gc-track-scan').disabled = false;
    gcElement('gc-track-bulk').disabled = false;
    await loadGenreTrackBackups();
    gcUpdateTrackSelection();
  }
}

function gcMappingsChanged() {
  gcTrackSelected.clear();
  gcTrackDrafts.clear();
  gcTrackOffset = 0;
  loadGenreTrackPage();
}
