const status = document.querySelector('#copy-status');

function report(text) {
  if (!status) return;
  status.textContent = text;
  clearTimeout(report.timer);
  report.timer = setTimeout(() => { status.textContent = ''; }, 2600);
}

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    report('Скопировано.');
    return true;
  } catch (error) {
    report('Не удалось скопировать. Выделите текст вручную.');
    return false;
  }
}

document.querySelectorAll('[data-copy-target]').forEach((button) => {
  button.addEventListener('click', () => {
    const target = document.querySelector(button.dataset.copyTarget);
    if (target) copyText(target.textContent.trim());
  });
});

const ask = document.querySelector('#ask-keychik');
ask?.addEventListener('click', async () => {
  const text = 'https://forge.sabini.ch/mcp';
  await copyText(text);
  await customElements.whenDefined('pixel-assistant');
  const keychik = document.querySelector('#keychik');
  keychik?.say?.('Адрес MCP скопирован. Отдай его агенту, и он найдёт каталог без значка.',
                 { reason: 'manual', duration: 6500 });
});
