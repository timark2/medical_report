(() => {
  const $ = (id) => document.getElementById(id);
  const input = $('file-input');
  const cameraInput = $('camera-input');
  const drop = $('drop-zone');
  const fileList = $('file-list');
  const analyzeButton = $('analyze-button');
  const clearButton = $('clear-files');
  let selectedFiles = [];
  let currentTask = null;
  let toastTimer = null;

  function toast(message) {
    const node = $('toast'); node.textContent = message; node.classList.add('show');
    clearTimeout(toastTimer); toastTimer = setTimeout(() => node.classList.remove('show'), 3200);
  }
  function formatBytes(bytes) { return bytes < 1024*1024 ? `${Math.max(1,Math.round(bytes/1024))} КБ` : `${(bytes/1024/1024).toFixed(1)} МБ`; }
  function addFiles(files) {
    const allowed = /\.(png|jpe?g|bmp|webp|tiff?)$/i;
    let added = 0;
    [...files].forEach(file => {
      if (!allowed.test(file.name) && !file.type.startsWith('image/')) { toast(`Формат файла «${file.name}» не поддерживается`); return; }
      if (file.size > 20*1024*1024) { toast(`Файл «${file.name}» больше 20 МБ`); return; }
      if (selectedFiles.some(existing => existing.name === file.name && existing.size === file.size && existing.lastModified === file.lastModified)) return;
      if (selectedFiles.length >= 20) { toast('Можно добавить не более 20 изображений'); return; }
      selectedFiles.push(file); added++;
    });
    renderFiles();
    if (added) toast(`Добавлено файлов: ${added}`);
  }
  function renderFiles() {
    fileList.innerHTML = '';
    fileList.classList.toggle('hidden', !selectedFiles.length);
    selectedFiles.forEach((file, index) => {
      const row = document.createElement('div'); row.className = 'file-item';
      const thumb = document.createElement('img'); thumb.className = 'file-thumb'; thumb.alt = '';
      if (file.type.startsWith('image/') && !/\.tiff?$/i.test(file.name)) thumb.src = URL.createObjectURL(file); else thumb.src = '/static/icon.svg';
      const meta = document.createElement('div'); meta.className = 'file-meta';
      const name = document.createElement('b'); name.textContent = file.name;
      const size = document.createElement('small'); size.textContent = formatBytes(file.size);
      meta.append(name, size);
      const remove = document.createElement('button'); remove.type = 'button'; remove.className = 'remove-file'; remove.setAttribute('aria-label', `Удалить ${file.name}`); remove.textContent = '×'; remove.onclick = () => { selectedFiles.splice(index,1); renderFiles(); };
      row.append(thumb,meta,remove); fileList.append(row);
    });
    analyzeButton.disabled = !selectedFiles.length || !!currentTask;
    clearButton.disabled = !selectedFiles.length || !!currentTask;
  }
  input.addEventListener('change', () => { addFiles(input.files); input.value = ''; });
  cameraInput.addEventListener('change', () => { addFiles(cameraInput.files); cameraInput.value = ''; });
  $('pick-gallery').addEventListener('click', () => input.click());
  $('pick-camera').addEventListener('click', () => cameraInput.click());
  clearButton.addEventListener('click', () => { selectedFiles = []; renderFiles(); });
  ['dragenter','dragover'].forEach(event => drop.addEventListener(event, e => { e.preventDefault(); drop.classList.add('dragging'); }));
  ['dragleave','drop'].forEach(event => drop.addEventListener(event, e => { e.preventDefault(); drop.classList.remove('dragging'); }));
  drop.addEventListener('drop', e => addFiles(e.dataTransfer.files));

  async function refreshModels() {
    $('refresh-model').disabled = true;
    try {
      const response = await fetch('/api/models'); const data = await response.json();
      $('model-name').textContent = data.current || 'Модель не выбрана';
      $('model-status').textContent = data.message || 'Проверка завершена';
      $('connection-label').textContent = data.models?.length ? 'Система готова' : 'Нет подключения к Ollama';
      $('model-name').parentElement.parentElement.classList.toggle('ready', !!data.models?.length);
      if (!data.models?.length) $('model-status').textContent = data.message || 'Запустите Ollama на компьютере';
    } catch (error) { $('connection-label').textContent = 'Нет связи с сервером'; $('model-name').textContent = 'Сервер недоступен'; $('model-status').textContent = 'Проверьте запуск MedReport Web'; }
    finally { $('refresh-model').disabled = false; }
  }
  $('refresh-model').addEventListener('click', refreshModels);

  function setSteps(progress, done = false) {
    const steps = [ $('state-1').parentElement, $('state-2').parentElement, $('state-3').parentElement ];
    steps.forEach((step, i) => {
      step.classList.remove('active','done');
      if (done || progress >= (i+1)*32) { step.classList.add('done'); step.querySelector('.step-state').textContent = 'Готово'; }
      else if (i === Math.min(2, Math.floor(progress/34))) { step.classList.add('active'); step.querySelector('.step-state').textContent = 'В работе'; }
      else step.querySelector('.step-state').textContent = 'Ожидание';
    });
  }
  async function startAnalysis() {
    if (!selectedFiles.length || currentTask) return;
    const form = new FormData(); selectedFiles.forEach(file => form.append('files', file, file.name));
    analyzeButton.disabled = true; clearButton.disabled = true; analyzeButton.querySelector('span:first-child').textContent = 'Запускаем…';
    $('progress-area').classList.remove('hidden'); $('empty-results').classList.add('hidden');
    $('progress-message').textContent = 'Загрузка документов…'; $('progress-percent').textContent = '0%'; $('progress-fill').style.width = '0%'; setSteps(0);
    try {
      const response = await fetch('/api/analyze', {method:'POST', body:form});
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || 'Не удалось начать анализ');
      currentTask = data.task_id; renderFiles(); await pollTask();
    } catch (error) { toast(error.message || 'Ошибка подключения'); finishUI(); $('progress-message').textContent = 'Не удалось запустить анализ'; }
  }
  analyzeButton.addEventListener('click', startAnalysis);
  async function pollTask() {
    while (currentTask) {
      let response, task;
      try { response = await fetch(`/api/tasks/${currentTask}`); task = await response.json(); }
      catch { throw new Error('Потеряно соединение с сервером'); }
      if (!response.ok) throw new Error(task.detail || 'Не удалось получить статус');
      $('progress-fill').style.width = `${task.progress || 0}%`; $('progress-percent').textContent = `${task.progress || 0}%`; $('progress-message').textContent = task.message || 'Обработка…'; setSteps(task.progress || 0);
      if (task.status === 'done') {
        const resultResponse = await fetch(`/api/tasks/${currentTask}/result`); const result = await resultResponse.json();
        if (!resultResponse.ok) throw new Error(result.detail || 'Не удалось получить отчёт');
        renderReport(result.data, result.report_text, currentTask); setSteps(100,true); $('progress-fill').style.width = '100%'; $('progress-percent').textContent = '100%'; $('progress-message').textContent = 'Анализ завершён'; toast('Отчёт успешно сформирован'); finishUI(); return;
      }
      if (task.status === 'error') throw new Error(task.message || 'Ошибка анализа');
      await new Promise(resolve => setTimeout(resolve, 1100));
    }
  }
  function finishUI() { currentTask = null; analyzeButton.querySelector('span:first-child').textContent = 'Начать анализ'; renderFiles(); }
  function statusClass(status) {
    const s = String(status || '').toLowerCase();
    if (!s) return 'unknown';
    if (s.includes('норм') || s.includes('normal')) return 'normal';
    if (s.includes('выше') || s.includes('ниже') || s.includes('повыш') || s.includes('пониж') || s.includes('high') || s.includes('low') || s.includes('отклон')) return s.includes('ниже') || s.includes('пониж') || s.includes('low') ? 'low' : 'high';
    return 'unknown';
  }
  function pill(status) { const span = document.createElement('span'); span.className = `status-pill ${statusClass(status)}`; span.textContent = status || 'Не определено'; return span; }
  function safe(value) { return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
  function renderReport(data, reportText, taskId) {
    const docs = data.documents || []; const allValues = docs.flatMap(d => (d.values || []).map(v => ({...v, docTitle:d.title || d.document_type || 'Документ', docDate:d.date || ''})));
    const deviations = data.deviations || [];
    $('metric-docs').textContent = docs.length; $('metric-values').textContent = allValues.length; $('metric-alerts').textContent = deviations.length;
    $('deviation-tab-count').textContent = deviations.length;
    $('empty-results').classList.add('hidden'); $('result-content').classList.remove('hidden'); $('report-actions').classList.remove('hidden');
    $('download-pdf').href = `/api/tasks/${taskId}/export.pdf`; $('download-txt').href = `/api/tasks/${taskId}/export.txt`;
    $('result-notice').textContent = `Обработано документов: ${docs.length}. Распознано показателей: ${allValues.length}. Модель: ${(data.stats || {}).model || 'Ollama'}. Проверьте значения по исходным документам.`;
    if (!allValues.length) $('tab-indicators').innerHTML = '<div class="empty-state"><h3>Показатели не распознаны</h3><p>Попробуйте загрузить более чёткое фото или проверить выбранную модель.</p></div>';
    else $('tab-indicators').innerHTML = `<div class="data-table-wrap"><table class="data-table"><thead><tr><th>ПОКАЗАТЕЛЬ</th><th>ЗНАЧЕНИЕ</th><th>РЕФЕРЕНС</th><th>СТАТУС</th><th>ДОКУМЕНТ</th></tr></thead><tbody>${allValues.map(v => `<tr><td>${safe(v.name)}</td><td><b>${safe(v.value || '—')}</b> ${safe(v.unit || '')}</td><td>${safe(v.reference || '—')}</td><td>${pill(v.status).outerHTML}</td><td>${safe(v.docDate || v.docTitle)}</td></tr>`).join('')}</tbody></table></div>`;
    $('tab-deviations').innerHTML = deviations.length ? `<div class="deviation-list">${deviations.map(d => `<div class="deviation-item"><span class="deviation-mark">!</span><div><b>${safe(d)}</b><p>Проверьте показатель по оригиналу анализа и обсудите результат с врачом.</p></div></div>`).join('')}</div>` : '<div class="empty-state"><h3>Отклонения не указаны</h3><p>Это не гарантирует отсутствие проблем. Проверьте распознанные данные и референсные интервалы.</p></div>';
    const groups = data.groups || [];
    $('tab-dynamics').innerHTML = groups.length ? `<div class="dynamics-list">${groups.map(g => `<div class="dynamics-card"><div><b>${safe(g.name)}</b><p>${safe(g.unit || '')}${g.reference ? ` · Референс: ${safe(g.reference)}` : ''}</p><p>${safe(g.dynamics || 'Описание динамики не сформировано')}</p></div><div class="dynamics-track">${(g.measurements || []).map((m,i) => `${i?'<span class="dynamics-arrow">→</span>':''}<span class="dynamics-point">${safe(m.value || '—')} ${safe(m.unit || g.unit || '')}<br><small>${safe(m.date || m.document_label || `Измерение ${i+1}`)}</small></span>`).join('')}</div></div>`).join('')}</div>` : '<div class="empty-state"><h3>Пока нет данных для сравнения</h3><p>Загрузите анализы, выполненные в разные даты, чтобы просмотреть динамику показателей.</p></div>';
    $('tab-documents').innerHTML = `<div class="document-list">${docs.map((d,i) => `<div class="document-card"><div class="document-card-top"><b>${safe(d.title || d.document_type || `Документ ${i+1}`)}</b><small>${safe(d.date || 'Дата не распознана')}</small></div><p>${(d.values || []).length} показателей · ${safe(d.source_path ? d.source_path.split(/[\\/]/).pop() : 'Загруженное изображение')}</p></div>`).join('')}</div>`;
    $('result-content').dataset.reportText = reportText || '';
    document.querySelectorAll('.result-tab').forEach(btn => btn.addEventListener('click', () => {
      document.querySelectorAll('.result-tab').forEach(b => b.classList.toggle('active', b === btn));
      ['indicators','deviations','dynamics','documents'].forEach(tab => $(`tab-${tab}`).classList.toggle('hidden', tab !== btn.dataset.tab));
    }));
  }
  refreshModels();
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('/static/sw.js?v=2').catch(() => {});
})();
