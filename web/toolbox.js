'use strict';
const el = id => document.getElementById(id);
const request = window.fetch.bind(window);
window.fetch = async (...args) => {
  const response = await request(...args);
  if (response.status === 401) location.reload();
  return response;
};

async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(body)
  });
  const data = await response.json();
  if (!response.ok || data.ok === false) throw Error(data.error || 'Request failed');
  return data;
}

let systemStatus, config, impactData;
const sectionKeys = ['overview','mappings','tracks','backups'];
const scoped = ['dashboard','duplicates','albumgenres','genrecollapser','sidecars','releasedates','audioid'];
function navigateTool(tab) {
  const parts = location.hash.slice(1).split('/');
  const pane = tab === 'genrecollapser' ? (sectionKeys.includes(parts[1]) ? parts[1] : 'overview') : '';
  const target = '#' + tab + (pane ? '/' + pane : '');
  if (target !== location.hash) history.pushState({}, '', target);
  if (pane) activatePanel(pane);
  document.querySelector('.system').open = false;
  const group = document.querySelector('.nav-item[data-tab="'+tab+'"]')?.closest('details');
  if (group) group.open = true;
  el('index-line').hidden = !scoped.includes(tab);
  document.querySelector('.main-content').scrollTop = 0;
}

function activatePanel(pane) {
  for (const panel of document.querySelectorAll('[data-panel]')) panel.hidden = panel.dataset.panel !== pane;
  for (const tab of document.querySelectorAll('[data-pane]')) {
    const active = tab.dataset.pane === pane;
    tab.classList.toggle('btn-primary',active);
    tab.classList.toggle('btn-secondary',!active);
    tab.setAttribute('aria-pressed',active);
  }
  if (pane === 'backups') loadAlbumBatches();
  if (pane === 'overview' && gcState?.groups) renderOverview();
}

function initToolbox() {
  const route = () => switchTab(location.hash.slice(1).split('/')[0] || 'dashboard');
  window.addEventListener('hashchange', route);
  const compact = matchMedia('(max-width: 960px)');
  function collapse(value) {
    document.body.classList.toggle('rail', value);
    el('collapse').setAttribute('aria-expanded', !value);
    if (value) document.querySelectorAll('.category').forEach(item => item.open = true);
  }
  collapse(compact.matches || localStorage.sidebar === 'rail');
  compact.onchange = () => collapse(compact.matches || localStorage.sidebar === 'rail');
  el('collapse').onclick = () => {
    collapse(!document.body.classList.contains('rail'));
    localStorage.sidebar = document.body.classList.contains('rail') ? 'rail' : 'full';
  };
  document.addEventListener('click', event => {
    if (!event.target.closest('.system') || event.target.closest('.menu button')) document.querySelector('.system').open = false;
  });
  for (const button of document.querySelectorAll('[data-pane]')) button.onclick = () => {
    const pane = button.dataset.pane;
    if (!location.hash.endsWith('/'+pane)) history.pushState({}, '', '#genrecollapser/'+pane);
    activatePanel(pane);
  };
  el('refresh-stats').onclick = refreshStats;
  el('incremental').onclick = () => startGlobalLibraryScanJob(true);
  el('open-schedules').onclick = () => switchTab('history');
  el('open-bin').onclick = openBin;
  el('sign-out').onclick = async () => { await api('/api/auth/logout',{}); location.reload(); };
  el('version').onclick = () => info('Plexamp Toolbox v'+systemStatus.version, systemStatus.changes);
  el('timing').onchange = timing;
  el('schedule-form').onreset = () => {
    delete el('schedule-form').dataset.id;
    el('save-schedule').textContent = 'Add Schedule';
    setTimeout(timing);
  };
  initWizard();
  el('album-restore').onclick = async () => {
    if (!confirm('Restore the original genre values for this batch?')) return;
    try {
      await api('/api/album-genres/restore',{id:el('album-batches').value});
      albumGenreScanLoaded = false;
      showToast('Genres restored','success');
      loadGenreTrackPage();
      loadSystemStatus();
    } catch (error) { showToast(error.message,'error'); }
  };
  route();
  if (currentTab !== 'dashboard') loadSystemStatus();
  if (currentTab !== 'duplicates') loadDuplicateGroups();
}

function loadSavedFields(cfg) {
  config = cfg;
  el('recycle').checked = !!cfg.recycle;
  for (const [id, saved] of [['cfg-plex-token',cfg.plex.token_saved],['cfg-acoustid-key',cfg.acoustid.api_key_saved],['cfg-acoustid-user-key',cfg.acoustid.user_key_saved]]) {
    el(id).value = '';
    el(id).placeholder = saved ? 'Saved · leave blank to keep' : 'Not configured';
  }
}

function displayStatus(data) {
  systemStatus = data;
  el('version').textContent = 'v'+data.version;
  const idx = data.index;
  el('index-line').textContent = (idx.stamp ? 'Shared scan · '+formatScheduleDate(idx.stamp) + (idx.full ? ' · Full' : ' · Incremental') : 'No shared scan yet') +
    (idx.dirty ? ' · Files changed since scan' : '') + (idx.plex_error ? ' · Plex sync incomplete' : idx.plex_skipped ? ' · Local only' : '');
  if (data.setup && !el('wizard').open) openSetup();
  if (currentTab !== 'dashboard') refreshStats();
}

let statsBusy = false;
async function refreshStats() {
  if (statsBusy) return;
  statsBusy = true;
  const status = el('plex-status-indicator');
  const keys = ['artists','albums','tracks','genres'];
  el('stats-info').textContent = 'Contacting Plex…';
  el('refresh-stats').disabled = true;
  try {
    const data = await api('/api/library/stats');
    for (const key of keys) el('count-'+key).textContent = data[key].toLocaleString();
    el('stats-info').textContent = data.library+' · Updated '+new Date().toLocaleTimeString();
    status.className = 'status-indicator online';
    status.querySelector('.status-text').textContent = 'Plex connected';
  } catch (error) {
    for (const key of keys) el('count-'+key).textContent = '—';
    el('stats-info').textContent = error.message;
    status.className = 'status-indicator offline';
    status.querySelector('.status-text').textContent = 'Check Plex settings';
  } finally { statsBusy = false; el('refresh-stats').disabled = false; }
}

async function recentActivity() {
  const container = el('recent');
  try {
    const {history: items} = await api('/api/history?limit=5');
    container.replaceChildren();
    if (!items.length) container.textContent = 'Your scans and jobs will appear here.';
    for (const item of items) {
      const button = document.createElement('button');
      button.className = 'activity';
      button.onclick = () => showHistoryJob(item.id);
      button.innerHTML = '<span class="state"></span><strong></strong><span class="desc"></span><time></time>';
      const [state,title,desc,date] = button.children;
      state.classList.add(item.status);
      state.textContent = item.status;
      title.textContent = item.tool_name;
      desc.textContent = item.summary;
      date.textContent = formatRelativeTime(item.started_at);
      container.append(button);
    }
  } catch (error) { container.textContent = error.message; }
}

function showScanProgress(task) {
  const panel = el('progress');
  panel.hidden = !task;
  el('incremental').disabled = !!task;
  if (!task) return;
  const steps = {discover:'Discover files',duplicates:'Read metadata',matching:'Compare tracks',album_genres:'Index genres',
    genre_catalog:'Sync Plex genres',plex_tracks:'Match Plex tracks',release_dates:'Audit releases',sidecars:'Find orphans',complete:'Finish'};
  const index = Object.keys(steps).indexOf(task.stage);
  panel.replaceChildren();
  const label = document.createElement('strong');
  label.textContent = task.progress+'%';
  panel.append(label);
  Object.values(steps).forEach((name,i) => {
    const step = document.createElement('span');
    step.className = i < index ? 'done' : i === index ? 'working' : '';
    step.textContent = name;
    panel.append(step);
  });
}

function timing() {
  const cron = el('timing').value === 'cron';
  el('hours-label').hidden = cron;
  el('cron-label').hidden = !cron;
  el('cron').disabled = !cron;
  el('cron').required = cron;
  el('schedule-interval-hours').disabled = cron;
}

function editSchedule(id) {
  const item = savedSchedules.find(x => x.id === id);
  el('schedule-form').dataset.id = id;
  el('schedule-tool').value = item.tool;
  el('timing').value = item.options.cron ? 'cron' : 'interval';
  el('cron').value = item.options.cron || '';
  el('schedule-interval-hours').value = item.interval_minutes / 60;
  el('schedule-debug').checked = item.debug;
  el('save-schedule').textContent = 'Save schedule';
  timing();
  el('schedule-tool').focus();
}

function openSetup() {
  el('setup-dir').value = config.music_dir;
  el('setup-root').value = config.plex.plex_root;
  el('setup-url').value = config.plex.url;
  el('libraries').replaceChildren();
  el('setup-token').value = '';
  el('setup-error').textContent = '';
  el('setup-token').placeholder = config.plex.token_saved ? 'Saved · leave blank to keep' : 'Plex token';
  el('skip').textContent = systemStatus.setup ? 'Keep existing settings' : 'Cancel';
  el('diagnostics').textContent = Object.entries(systemStatus.utilities).map(([name,ok]) => name+(ok ? ' available' : ' missing')).join(' · ');
  el('wizard').showModal();
}

function initWizard() {
  el('setup-again').onclick = openSetup;
  el('wizard').oncancel = event => { if (systemStatus.setup) event.preventDefault(); };
  const credentials = () => ({url:el('setup-url').value.trim(), token:el('setup-token').value.trim()});
  for (const id of ['setup-url','setup-token']) el(id).oninput = () => el('libraries').replaceChildren();
  async function connect() {
    el('setup-error').textContent = '';
    el('libraries').replaceChildren();
    el('connect').disabled = true;
    try {
      const data = await api('/api/plex/test',credentials());
      for (const section of data.sections.filter(s => s.type === 'artist')) {
        el('libraries').add(new Option(section.title,section.id,false,Number(section.id) === Number(config.plex.section_id)));
      }
      if (!el('libraries').options.length) throw Error('No music libraries found.');
    } catch (error) { el('setup-error').textContent = error.message; }
    finally { el('connect').disabled = false; }
  }
  el('connect').onclick = connect;
  el('skip').onclick = async () => {
    try {
      if (systemStatus.setup) await api('/api/setup',{keep:true});
      systemStatus.setup = false;
      el('wizard').close();
    } catch (error) { el('setup-error').textContent = error.message; }
  };
  el('setup').onsubmit = async event => {
    event.preventDefault();
    const music_dir = el('setup-dir').value.trim();
    const plex = credentials();
    if (plex.url && !el('libraries').value) {
      await connect();
      if (el('libraries').value) el('setup-error').textContent = 'Choose your library and save to finish.';
      return;
    }
    try {
      await api('/api/setup',{music_dir,plex:{...plex,section_id:Number(el('libraries').value) || config.plex.section_id,
        host_root: music_dir === config.music_dir ? config.plex.host_root : music_dir,plex_root:el('setup-root').value.trim()}});
      systemStatus.setup = false;
      el('wizard').close();
      if (el('setup-scan').checked) await startGlobalLibraryScanJob(true);
      location.reload();
    } catch (error) { el('setup-error').textContent = error.message; }
  };
}

function info(title, lines) {
  el('info-title').textContent = title;
  const container = el('info-content');
  container.replaceChildren();
  for (const line of lines) {
    const row = document.createElement('p');
    row.textContent = line;
    container.append(row);
  }
  if (!el('info').open) el('info').showModal();
  return container;
}

function confirmRemoval(label, paths, directories = false) {
  const dialog = el('removal');
  const recycle = config.recycle && !directories;
  el('remove-heading').textContent = 'Remove ' + label + '?';
  el('remove-message').textContent = (recycle ? 'Restore from System → Recycle bin.' : 'This cannot be undone in Toolbox.') +
    '\n\n' + paths.slice(0,5).join('\n') + (paths.length > 5 ? '\n… and '+(paths.length-5)+' more' : '');
  el('remove-confirm').textContent = recycle ? 'Move to recycle bin' : 'Delete permanently';
  dialog.returnValue = '';
  return new Promise(resolve => {
    dialog.onclose = () => resolve(dialog.returnValue === 'remove');
    dialog.showModal();
  });
}

async function openBin() {
  try {
    const {files} = await api('/api/recycle');
    const container = info('Recycle bin',files.length ? [] : ['No recycled files. Enable the recycle bin in Settings.']);
    for (const file of files) {
      const row = document.createElement('p');
      row.textContent = file.name+' · '+formatScheduleDate(file.removed)+' ';
      const button = document.createElement('button');
      button.className = 'plain';
      button.textContent = 'Restore';
      button.onclick = async () => {
        try { await api('/api/recycle/restore',{id:file.id}); openBin(); loadSystemStatus(); loadDuplicateGroups(); }
        catch (error) { row.textContent = error.message; }
      };
      row.append(button);
      container.append(row);
    }
  } catch (error) { showToast(error.message,'error'); }
}

async function loadOrphans() {
  if (sidecarScanBusy || emptyDirScanBusy || emptyDirScanComplete) return;
  const data = await api('/api/library/orphans');
  if (!data.orphans) return;
  orphanedSidecarsData = data.orphans;
  sidecarScanComplete = true;
  el('sidecars-counter').textContent = data.orphans.length+' orphaned files from the latest scan';
  renderSidecars();
}

async function loadAlbumBatches() {
  const {batches} = await api('/api/album-genres/backups');
  el('album-batches').replaceChildren(...batches.map(id => new Option(id,id)));
  el('album-restore').disabled = !batches.length;
  if (!batches.length) el('album-batches').add(new Option('No album edits',''));
}

function groupedGenres(genres) {
  const names = new Map();
  for (const genre of genres) {
    const key = gcKey(genre.name);
    if (!names.has(key)) names.set(key,{...genre,variants:[]});
    names.get(key).variants.push(genre.name);
  }
  return [...names.values()];
}

function trackCount(source) {
  if (!impactData?.available) return '';
  return ' · '+(impactData.counts[gcKey(source)] || 0).toLocaleString()+' tracks';
}

async function previewMapping(sources, targets) {
  const data = await gcRequest('/impact',{sources,targets});
  const message = targets.length ? 'Map '+sources.join(', ')+' to '+targets.join(' / ')+'?' : 'Remove the mapping for '+sources[0]+'?';
  const impact = data.available ? data.matched+' matching tracks · '+data.changed+' proposals would change across '+data.available+' indexed tracks.' : 'Run a shared scan for track counts.';
  return confirm([message,impact,...data.examples,data.dirty ? 'Files changed after indexing. Scan changes to refresh the preview.' : '',
    'Saving updates proposals only.'].filter(Boolean).join('\n\n'));
}

async function moveGenre(name, primary) {
  const rule = gcState.rules.find(r => gcKey(r.source) === gcKey(name));
  const targets = [primary,...(rule?.targets.slice(1) || []).filter(v => gcKey(v) !== gcKey(primary))];
  try {
    if (!await previewMapping([name],targets)) return;
    gcState = await gcRequest('/rules',{sources:[name],targets});
    gcRender();
    gcMappingsChanged();
  } catch (error) { showToast(error.message,'error'); }
}

let overviewRun = 0;
async function renderOverview() {
  if (!gcState.groups) return;
  const run = ++overviewRun;
  const dashboard = el('gc-overview');
  const total = gcState.genres.length;
  const mapped = new Set(gcState.rules.map(r => gcKey(r.source)));
  const unmapped = gcState.genres.filter(g => !mapped.has(gcKey(g.name))).length;
  const primary = gcState.groups.length;
  const reduction = total ? (100-100*primary/total).toFixed(1) : '0';
  dashboard.innerHTML = `<div class="section-line"><h3>${total} source names → ${primary} primary genres</h3>
    <span class="state completed">${reduction}% reduction</span></div>
    <p>${gcState.rules.length} mappings · ${unmapped} unmapped names · Up to ${gcState.max_outputs} genres per track</p>
    <p id="impact-note">Counting indexed tracks…</p>`;
  try {
    const result = await gcRequest('/impact',{});
    if (run !== overviewRun) return;
    impactData = result;
    el('impact-note').textContent = result.available ? result.available.toLocaleString()+' indexed sources'+
      (result.dirty ? ' · Files changed since scan' : '')+' · ' : 'Run a shared scan to see track counts. ';
    const stale = document.createElement('button');
    stale.className = 'plain';
    stale.textContent = result.stale+' tracks need reprocessing →';
    stale.onclick = () => {
      el('gc-track-filter').value = 'mapping_changed';
      el('gc-track-search').value = '';
      gcTrackOffset = 0;
      document.querySelector('[data-pane="tracks"]').click();
      loadGenreTrackPage();
    };
    el('impact-note').append(stale);
    gcRenderRules();
    gcRenderCatalog();
  } catch (error) {
    if (run !== overviewRun) return;
    el('impact-note').textContent = error.message;
  }
  const tree = el('gc-groups');
  const opened = [...tree.querySelectorAll('details[open]')].map(d => d.dataset.primary);
  tree.replaceChildren();
  for (const group of gcState.groups) {
    const branch = document.createElement('details');
    branch.dataset.primary = group.primary;
    branch.open = opened.includes(group.primary);
    const title = document.createElement('summary');
    const names = groupedGenres(group.entries.map(e => ({name:e.source,subgenres:e.subgenres})));
    title.textContent = group.primary+' · '+names.length;
    branch.append(title);
    branch.ondragover = event => { event.preventDefault(); branch.classList.add('drop'); };
    branch.ondragleave = () => branch.classList.remove('drop');
    branch.ondrop = event => {
      event.preventDefault();
      branch.classList.remove('drop');
      const name = event.dataTransfer.getData('application/x-genre');
      if (name && gcState.genres.some(g => g.name === name)) moveGenre(name,group.primary);
    };
    for (const item of names) {
      const leaf = document.createElement('button');
      leaf.className = 'leaf';
      leaf.draggable = true;
      leaf.title = 'Drag to move or click to edit';
      leaf.textContent = item.variants.join(' / ')+(item.subgenres.length ? ' → '+item.subgenres.join(' / ') : '')+trackCount(item.name);
      leaf.ondragstart = event => event.dataTransfer.setData('application/x-genre',item.name);
      leaf.onclick = () => {
        gcSelected.clear();
        gcSelected.add(item.name);
        gcRenderCatalog();
        const targets = [group.primary,...item.subgenres];
        gcTargetCount = Math.max(targets.length,2);
        gcRenderTargets(gcTargetCount);
        document.querySelectorAll('#gc-target-fields input').forEach((field,i) => field.value = targets[i] || '');
        document.querySelector('[data-pane="mappings"]').click();
        el('gc-rule-form').scrollIntoView({block:'center'});
      };
      branch.append(leaf);
    }
    tree.append(branch);
  }
  if (!total) tree.textContent = 'Load genres from Plex to build your genre tree.';
}

function refreshEditedFiles() {
  albumGenreScanLoaded = false;
  loadSystemStatus();
  loadDuplicateGroups();
}

// A scheduled job may start and finish entirely between two polls.
let previousTasks = null;
function refreshFinishedJobs(tasks, active) {
  const old = previousTasks;
  previousTasks = new Map(tasks.map(t => [t.id,t.status]));
  if (!old) return;
  const finished = tasks.filter(t => t.status !== 'running' && t.id !== active &&
    (!old.has(t.id) || old.get(t.id) === 'running'));
  if (!finished.length) return;
  if (currentTab === 'history') { loadHistory(); loadSchedules(); }
  if (currentTab === 'dashboard') recentActivity();
  for (const task of finished) {
    if (task.tool === 'libraryscan') {
      globalLibraryScanRunning = false;
      for (const id of ['global-library-scan-btn','btn-full-scan-duplicates','btn-scan-duplicates']) el(id).disabled = false;
      handleTaskFinished(task);
    } else if (task.status === 'completed') {
      if (task.tool === 'duplicates') loadDuplicateGroups();
      if (task.tool === 'albumgenres' && currentTab === 'albumgenres') loadAlbumGenreCache();
      if (task.tool === 'releasedates') loadLatestReleaseDatesResults();
      if (task.tool === 'genrecollapser' && currentTab === 'genrecollapser' && !gcTrackJob) {
        loadGenreCollapser();
        loadGenreTrackPage();
      }
      if (task.tool === 'sidecars' && currentTab === 'sidecars') loadOrphans();
    }
  }
}

el('password-open').onclick = () => {
  el('password-message').textContent = '';
  el('password-dialog').showModal();
};
el('password-cancel').onclick = () => el('password-dialog').close();
el('password-dialog').onclose = () => el('password-form').reset();
el('password-form').onsubmit = async event => {
  event.preventDefault();
  const password = el('password-new').value;
  if (password !== el('password-repeat').value) {
    el('password-message').textContent = 'Passwords do not match.';
    return;
  }
  const submit = event.target.querySelector('[type="submit"]');
  submit.disabled = true;
  try {
    await api('/api/auth/password', {current:el('password-current').value,password});
    el('password-dialog').close();
    showToast('Password changed.', 'success');
  } catch (error) {
    el('password-message').textContent = error.message;
  } finally {
    submit.disabled = false;
  }
};
