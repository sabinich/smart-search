# Ключик: встраиваемый пиксельный ассистент

Веб-компонент `<pixel-assistant>` с пиксельным ключом, который подсказывает посетителю следующий шаг. Образ и реплики собраны под Store Softline: лицензии, офисные пакеты, продукты Касперского, корзина, счет, доставка и документы. Ноль зависимостей, обычные ES-модули, canvas 16 на 16.

Каталог `assistant/` это опциональная часть репозитория `smart-search`. Развернутое демо доступно на `https://forge.sabini.ch/assistant/`, запуск контейнера описан в `ansible/assistant.yml`.

На главной странице поиска Ключик подключается поверх без правки исходников приложения. Edge nginx подставляет перед `</body>` тег `<script type="module" src="/assistant/inject.js"></script>`, а модуль `inject.js` создает ассистента, скважину и панель промокода.

## Состав

| Файл | Что делает |
| --- | --- |
| `build_art.py` | генератор спрайтов, проверяет размер каждого кадра |
| `assistant-art.js` | кадры Ключика и чистая функция отрисовки `drawAssistant()` |
| `assistant-brain.js` | логика общения: очередь реплик, приветствие, скролл, простой, возврат |
| `pixel-assistant.js` | веб-компонент: shadow DOM, canvas, пузыри, API |
| `secret-reward.js` | одноразовый промокод для тайной двери |
| `inject.js` | встраивание в страницу поиска через nginx |
| `mcp.html` | страница с инструкцией по подключению ИИ-агента через MCP |
| `demo.html` | демо со скрытой скважиной и панелью промокода |
| `verify.mjs` | проверка кадров и логики без браузера (`node verify.mjs`) |

## Быстрый старт

```html
<script type="module" src="/assistant/pixel-assistant.js"></script>
<pixel-assistant position="bottom-left" scale="6" keyhole-selector="#secret-keyhole"></pixel-assistant>
```

Откройте `demo.html` через локальный сервер, модули не грузятся с `file://`:

```bash
cd assistant && python3 -m http.server 8000
# http://localhost:8000/demo.html
```

## Атрибуты

| Атрибут | По умолчанию | Описание |
| --- | --- | --- |
| `position` | `bottom-left` | `bottom-right`, `bottom-left`, `top-right`, `top-left`, `inline` |
| `scale` | `6` | размер пикселя в CSS-пикселях, от 2 до 10 |
| `messages` | встроенный набор | JSON-массив строк, из которых ассистент выбирает реплики |
| `storage-key` | `pixel-assistant-visits` | ключ `localStorage` для учета возвратов |
| `chat-selector` | нет | необязательный CSS-селектор кнопки чата, в демо не используется |
| `keyhole-selector` | `#secret-keyhole` | CSS-селектор замочной скважины на странице |
| `secret-message` | Нужна дверь. Прямо сейчас! | реплика пасхалки |
| `autostart` | `true` | `false` не запускает «мозг» автоматически |
| `hidden` | нет | скрыть элемент |

Слой ассистента стоит на `z-index: 9000`, чтобы не перекрывать элементы страницы.

Пример со своими репликами:

```html
<pixel-assistant
  position="bottom-left"
  scale="5"
  storage-key="shop-assistant"
  keyhole-selector="#secret-keyhole"
  messages='["Здесь офисные пакеты Microsoft.", "Счет формируется в корзине."]'>
</pixel-assistant>
```

## JavaScript API

```js
const m = document.querySelector('pixel-assistant');

m.say('Электронная лицензия приходит на почту.');
m.say('Срочно!', { duration: 8000 });
m.play('wave');
m.play('happy');
m.dismiss();
m.openChat();
m.resetPosition();
m.start(); m.stop();

// Глобальный фасад
window.PixelAssistant.say('Привет');
window.PixelAssistant.play('happy');
window.PixelAssistant.openChat();
window.PixelAssistant.hint();
window.PixelAssistant.reset();
window.PixelAssistant.create({ text: 'Я тоже здесь!', position: 'top-right', scale: 3 });
```

`openChat()` нажимает кнопку по `chat-selector` и возвращает `true`, если кнопка найдена. Реплика из кода приоритетна: она ставится в начало очереди «мозга».

## События

```js
m.addEventListener('assistant:say', (e) => {
  console.log(e.detail.text, e.detail.reason);
});
m.addEventListener('assistant:start', () => {});
m.addEventListener('assistant:chat', (e) => {
  console.log(e.detail.selector, e.detail.opened);
});
m.addEventListener('assistant:unlock', (e) => {
  console.log(e.detail.reward.code, e.detail.keyhole);
});
m.addEventListener('assistant:reward', (e) => {
  console.log(e.detail.code, e.detail.used);
});
```

`reason` для реплик: `greeting`, `return`, `context`, `scroll`, `idle`, `click`, `hover`, `manual`, `secret`, `reward`.

## Как работает «общение»

`createAssistantBrain()` в `assistant-brain.js` держит очередь не более 3 реплик с интервалом от 1.2 с и без повтора последней. Сам выбирает момент:

- приветствие через 0.9 с после загрузки, с учетом времени суток;
- реплика для повторного визита через `localStorage`;
- первая реплика при скролле страницы;
- реплики в простое, пока вкладка видна;
- реакция на клик, наведение и повторное открытие вкладки.

Визуальная часть: `requestAnimationFrame` переключает кадры с интервалом 130 мс, добавляет покачивание, мигание и поворот ключа. Пузырь печатает текст как терминал и закрывается по клику, по кнопке, по Escape или по таймеру. Уважается `prefers-reduced-motion`, анимация и печать отключаются.

## Клики и ссылка на MCP

Один клик поворачивает ключик. Два клика подряд в течение 1,8 секунды показывают рассказ про подключение внешнего ИИ-агента по MCP и ссылку на `/assistant/mcp.html`. Три клика активируют пасхалку. Раскладка кликов сбрасывается через 1,8 секунды после последнего нажатия.

## Пасхалка с дверью

В `assistant-brain.js` есть рандомайзер и таймер, но в веб-компоненте вероятность `secretChance` равна нулю. Пасхалку активирует только третий клик, случайные подсказки не перебивают рассказ про MCP.

Замочная скважина не существует на странице до активации пасхалки. Страница слушает реплику с причиной `secret`, создает элемент с селектором `keyhole-selector` и размещает его абсолютно в случайном месте документа ниже первого экрана. Чтобы найти скважину, нужно прокрутить страницу. Ключика можно взять мышью или пальцем и перетащить на нее.

Код из `secret-reward.js` это демонстрационный механизм. В боевом магазине скидку должен выпускать сервер и привязывать ее к корзине или аккаунту. Клиентский код нельзя считать защитой от повторного применения кода.

## Как менять спрайты

Править кадры руками нельзя. Нужно изменить функции в `build_art.py`, запустить `python3 build_art.py` и прогнать `node verify.mjs`. Скрипт сам проверит, что каждый кадр ровно 16 на 16 и что все символы есть в палитре.

## Доступность

- `<canvas>` внутри `<button>` с `aria-label`, Ключик доступен с клавиатуры;
- пузырь с `role="status" aria-live="polite"`, реплику слышно скринридером;
- кнопка закрытия пузыря имеет `aria-label`, Escape тоже закрывает реплику;
- фокус выделяется пунктирным контуром, `prefers-reduced-motion` уважается.

## Совместимость

Современные браузеры с поддержкой Web Components, Shadow DOM, ES-модулей и Canvas 2D (Chrome, Edge, Firefox, Safari 16+). Для Safari достаточно `type="module"`, сборка не нужна.
