'use strict';

const exportSelection = new Set();
let exportCatalog = [];
let exportBusy = false;

function visiblePlaylists() {
  const term = el('export-search').value.trim().toLocaleLowerCase();
  return exportCatalog.filter(p => p.title.toLocaleLowerCase().includes(term));
}

function updateExportSummary() {
  const n = exportSelection.size;
  const selected = exportCatalog.filter(p => exportSelection.has(p.id));
  const count = selected.every(p => p.count != null)
    ? ' · ' + selected.reduce((sum,p) => sum + Number(p.count), 0).toLocaleString() + ' tracks' : '';
  el('export-summary').textContent = n + (n === 1 ? ' playlist' : ' playlists') + count;
  el('export-download').disabled = !n || exportBusy;
  el('export-download').textContent = exportBusy ? 'Preparing…' :
    'Download ' + (n > 1 ? 'ZIP' : el('export-format').value.toUpperCase());
  el('export-clear').disabled = !n;
}

function renderExportList() {
  const list = el('export-list');
  list.replaceChildren();
  for (const p of visiblePlaylists()) {
    const row = document.createElement('label');
    const check = document.createElement('input');
    check.type = 'checkbox';
    check.checked = exportSelection.has(p.id);
    check.onchange = () => {
      if (check.checked) exportSelection.add(p.id);
      else exportSelection.delete(p.id);
      updateExportSummary();
    };
    const name = document.createElement('span');
    name.textContent = p.title;
    const detail = document.createElement('small');
    detail.textContent = (p.smart ? 'Smart · ' : '') + (p.count == null ? '—' : Number(p.count).toLocaleString());
    row.append(check, name, detail);
    list.append(row);
  }
  el('export-all').disabled = !list.childElementCount;
  if (!list.childElementCount) list.textContent = exportCatalog.length ? 'No matching playlists.' : 'No audio playlists found.';
  updateExportSummary();
}

async function loadExportPlaylists() {
  if (el('export-refresh').disabled) return;
  el('export-refresh').disabled = true;
  el('export-list').textContent = 'Loading playlists from Plex…';
  el('export-feedback').textContent = '';
  el('export-download').disabled = true;
  el('export-all').disabled = true;
  try {
    exportCatalog = (await api('/api/playlist-export/playlists')).playlists;
    const ids = new Set(exportCatalog.map(p => p.id));
    for (const id of exportSelection) if (!ids.has(id)) exportSelection.delete(id);
    renderExportList();
  } catch (error) {
    exportSelection.clear();
    exportCatalog = [];
    renderExportList();
    el('export-list').textContent = error.message;
  } finally {
    el('export-refresh').disabled = false;
  }
}

function exportOptions(reset) {
  const format = el('export-format').value;
  const playable = format.startsWith('m3u');
  const paths = el('export-paths');
  paths.options[0].disabled = playable;
  el('export-path-label').hidden = format === 'txt';
  if (reset) paths.value = playable ? 'plex' : 'none';
  const hints = {
    plex:'Uses the paths on your Plex server.',
    host:'Replaces the configured Plex Root with Host Root.',
    relative:'Place the exported playlist in your music root after downloading.',
    none:'File paths are omitted.'
  };
  el('export-help').textContent = format === 'txt' ? 'One artist and track title per line.' :
    hints[paths.value] + (playable ? ' Tracks without a usable path are skipped.' :
      ' Includes track order, artist, title, album, duration and Plex ID.');
  updateExportSummary();
}

async function downloadPlaylists() {
  if (!exportSelection.size || exportBusy) return;
  exportBusy = true;
  updateExportSummary();
  const status = el('export-feedback');
  status.textContent = 'Reading the selected playlists from Plex…';
  try {
    const response = await fetch('/api/playlist-export', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({playlist_ids:[...exportSelection],format:el('export-format').value,paths:el('export-paths').value})
    });
    if (!response.ok) throw Error((await response.json()).error || 'Export failed');
    const filename = decodeURIComponent(response.headers.get('Content-Disposition').split("UTF-8''")[1]);
    const link = document.createElement('a');
    link.href = URL.createObjectURL(await response.blob());
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    const skipped = Number(response.headers.get('X-Skipped-Count'));
    status.textContent = filename + ' · ' + response.headers.get('X-Track-Count') + ' tracks exported' +
      (skipped ? ' · ' + skipped + ' unavailable entries skipped' : '');
  } catch (error) {
    status.textContent = error.message;
  } finally {
    exportBusy = false;
    updateExportSummary();
  }
}

el('export-refresh').onclick = loadExportPlaylists;
el('export-search').oninput = renderExportList;
el('export-format').onchange = () => exportOptions(true);
el('export-paths').onchange = () => exportOptions(false);
el('export-download').onclick = downloadPlaylists;
el('export-all').onclick = () => {
  for (const p of visiblePlaylists()) exportSelection.add(p.id);
  renderExportList();
};
el('export-clear').onclick = () => {
  exportSelection.clear();
  renderExportList();
};
exportOptions(true);
