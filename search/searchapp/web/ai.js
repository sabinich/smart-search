const status = document.querySelector('#copy-status');

function report(text) {
  if (!status) return;
  status.textContent = text;
  clearTimeout(report.timer);
  report.timer = setTimeout(() => { status.textContent = ''; }, 2600);
}

async function copyText(text, target) {
  try {
    await navigator.clipboard.writeText(text);
    report('Скопировано.');
    return true;
  } catch (error) {
    if (target) {
      const range = document.createRange();
      range.selectNodeContents(target);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      report('Текст выделен. Нажмите Cmd/Ctrl+C.');
    } else {
      report('Не удалось скопировать. Выделите текст вручную.');
    }
    return false;
  }
}

document.querySelectorAll('[data-copy-target]').forEach((button) => {
  button.addEventListener('click', () => {
    const target = document.getElementById(button.dataset.copyTarget);
    if (target) copyText(target.textContent.trim(), target);
  });
});

const ask = document.querySelector('#ask-keychik');
ask?.addEventListener('click', async () => {
  const target = document.getElementById('cfg-url');
  if (!target) return;
  const copied = await copyText(target.textContent.trim(), target);
  await customElements.whenDefined('pixel-assistant');
  const message = copied
    ? 'Адрес MCP скопирован. Передай его агенту для подключения к каталогу.'
    : 'Адрес MCP выделен. Нажми Ctrl+C или Cmd+C, чтобы скопировать его.';
  document.querySelector('#keychik')?.say?.(message, { reason: 'manual', duration: 6500 });
});
