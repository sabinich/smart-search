(() => {
  "use strict";

  const mount = document.querySelector(".storefront #search");
  if (!mount) return;

  const productOrigin = "https://store.softline.ru";
  const imageOrigin = "https://img.softline.com";
  const stocked = new Set([true, "true", "available", "in_stock"]);
  const byId = (id) => document.getElementById(id);

  function catalogUrl(value, origin) {
    if (typeof value !== "string" || !value.trim()) return null;
    try {
      const url = new URL(value);
      if (url.protocol === "https:" && url.origin === origin && !url.username && !url.password) return url.href;
    } catch {
      // The catalog can contain an absent or malformed source URL.
    }
    return null;
  }

  function priceLabel(offer) {
    const amount = Number(offer.price);
    const currency = typeof offer.currency === "string" ? offer.currency.trim().toUpperCase() : "";
    if (!Number.isFinite(amount) || amount <= 0 || !/^[A-Z]{3}$/.test(currency)) return "Цена по запросу";
    return new Intl.NumberFormat("ru-RU", {
      style: "currency", currency: currency === "RUR" ? "RUB" : currency,
      minimumFractionDigits: Number.isInteger(amount) ? 0 : 2, maximumFractionDigits: 2,
    }).format(amount);
  }

  const shareDialog = byId("share-dialog");
  const shareInput = byId("share-url");
  const shareHelp = byId("share-help");
  const shareStatus = byId("share-status");
  let sharing = false;
  let shareNoticeTimer;

  function announceCopy() {
    clearTimeout(shareNoticeTimer);
    shareStatus.textContent = "Ссылка на товар скопирована.";
    shareNoticeTimer = setTimeout(() => { shareStatus.textContent = ""; }, 4200);
  }

  async function copyUrl(url) {
    if (!navigator.clipboard?.writeText) return false;
    try {
      await navigator.clipboard.writeText(url);
      return true;
    } catch {
      return false;
    }
  }

  async function shareOffer(offer) {
    const url = catalogUrl(offer?.url, productOrigin);
    if (!url || sharing || shareDialog.open) return;
    sharing = true;
    try {
      const data = { title: offer.title, url };
      if (typeof navigator.share === "function") {
        try {
          if (!navigator.canShare || navigator.canShare(data)) {
            await navigator.share(data);
            return;
          }
        } catch (error) {
          if (error?.name === "AbortError") return;
        }
      }
      if (await copyUrl(url)) {
        announceCopy();
      } else {
        shareHelp.textContent = "Вы можете скопировать ссылку вручную.";
        shareInput.value = url;
        shareDialog.showModal();
        shareInput.select();
      }
    } finally {
      sharing = false;
    }
  }

  byId("share-copy").addEventListener("click", async () => {
    if (await copyUrl(shareInput.value)) {
      if (shareDialog.open) shareDialog.close();
      announceCopy();
    } else if (shareDialog.open) {
      shareHelp.textContent = "Копирование недоступно. Ссылка выделена для ручного копирования.";
      shareInput.focus();
      shareInput.select();
    }
  });
  mount.addEventListener("softline:share-offer", (event) => void shareOffer(event.detail));

  function showcaseCard(offer) {
    const card = byId("showcase-card").content.firstElementChild.cloneNode(true);
    const link = card.querySelector("a");
    const share = card.querySelector("button");
    const title = offer.title.trim();
    const url = catalogUrl(offer.url, productOrigin);
    card.querySelector("h3").textContent = title;
    const category = card.querySelector(".storefront-product-category");
    category.textContent = offer.category || offer.vendor || "";
    category.hidden = !category.textContent;
    card.querySelector("strong").textContent = priceLabel(offer);

    if (url) {
      link.href = url;
      link.setAttribute("aria-label", title + " (новая вкладка)");
      share.hidden = false;
      share.title = "Поделиться товаром";
      share.setAttribute("aria-label", "Поделиться товаром: " + title);
      share.addEventListener("click", () => void shareOffer({ title, url }));
    }
    const image = card.querySelector("img");
    const imageUrl = catalogUrl(offer.image_url, imageOrigin);
    if (imageUrl) {
      const placeholder = image.nextElementSibling;
      placeholder.setAttribute("hidden", "");
      image.hidden = false;
      image.addEventListener("error", () => {
        image.hidden = true;
        placeholder.removeAttribute("hidden");
      }, { once: true });
      image.src = imageUrl;
    }
    return card;
  }

  const items = byId("showcase-items");
  const shelf = items.closest("section");
  const shelfStatus = byId("showcase-status");
  const shelfRetry = byId("showcase-retry");

  async function loadShowcase() {
    if (shelfRetry.getAttribute("aria-disabled") === "true") return;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    shelfRetry.setAttribute("aria-disabled", "true");
    shelfStatus.textContent = "Загружаем подборку…";
    items.setAttribute("aria-busy", "true");
    try {
      const response = await fetch("api/v1/showcase", { signal: controller.signal });
      if (!response.ok) throw new Error("Showcase unavailable");
      const data = await response.json();
      if (data?.kind !== "catalog" || !Array.isArray(data.items)) throw new Error("Invalid showcase");
      const seen = new Set();
      const cards = [];
      for (const offer of data.items) {
        const id = String(offer?.offer_id ?? "").trim();
        if (!id || seen.has(id) || !stocked.has(offer.availability) || offer.inventory === "quote"
            || typeof offer.title !== "string" || !offer.title.trim()) continue;
        seen.add(id);
        cards.push(showcaseCard(offer));
        if (cards.length === 8) break;
      }
      items.toggleAttribute("data-wrap", cards.length > 6);
      items.replaceChildren(...cards);
      shelfStatus.textContent = cards.length ? "" : "В подборке пока нет товаров в наличии. Воспользуйтесь поиском по каталогу.";
      if (document.activeElement === shelfRetry) byId("showcase-title").focus();
      shelfRetry.hidden = true;
    } catch {
      shelfStatus.textContent = "Подборка временно недоступна. Поиск по каталогу работает отдельно.";
      shelfRetry.hidden = false;
    } finally {
      clearTimeout(timeout);
      items.removeAttribute("aria-busy");
      shelfRetry.removeAttribute("aria-disabled");
    }
  }

  shelf.hidden = false;
  shelfRetry.addEventListener("click", () => void loadShowcase());
  void loadShowcase();

  function bindVoice() {
    const toggle = byId("voice-toggle");
    const toggleLabel = byId("voice-action-label");
    const panel = byId("voice-panel");
    const status = byId("voice-status");
    const review = byId("voice-review");
    const transcript = byId("voice-transcript");
    const stop = byId("voice-stop");
    const retry = byId("voice-retry");
    const sprite = mount.querySelector("pixel-assistant");
    const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
    const errors = {
      "not-allowed": "Доступ к микрофону запрещён. Разрешите его в браузере или введите запрос вручную.",
      "service-not-allowed": "Браузер не разрешил распознавание речи. Введите запрос вручную.",
      "audio-capture": "Микрофон недоступен. Проверьте подключение или введите запрос вручную.",
      "no-speech": "Не удалось разобрать речь. Повторите попытку или введите запрос вручную.",
      network: "Сервис распознавания недоступен. Повторите попытку или введите запрос вручную.",
      aborted: "Запись остановлена. Повторите попытку или введите запрос вручную.",
    };
    const failed = "Не удалось распознать речь. Повторите попытку или введите запрос вручную.";
    let active;
    let spriteModule;

    function playSprite(animation) {
      if (reducedMotion.matches) return;
      spriteModule ??= import("/assistant/pixel-assistant.js").catch(() => null);
      void spriteModule.then(() => {
        if (!panel.hidden) sprite?.play?.(animation);
      });
    }

    function release(attempt) {
      clearTimeout(attempt.timer);
      active = undefined;
    }

    function abort() {
      if (!active) return;
      const attempt = active;
      release(attempt);
      attempt.recognition.abort();
    }

    function finish(message, canRetry = true) {
      const restoreFocus = document.activeElement === stop;
      stop.hidden = true;
      stop.removeAttribute("aria-disabled");
      retry.hidden = !canRetry;
      if (review.hidden) status.textContent = message;
      if (restoreFocus) (review.hidden ? retry : transcript).focus();
    }

    function closeVoice() {
      abort();
      panel.hidden = true;
      toggle.setAttribute("aria-expanded", "false");
      toggleLabel.textContent = "Говорить";
      status.textContent = "";
      review.hidden = true;
      transcript.value = "";
      transcript.setCustomValidity("");
    }

    function startVoice() {
      review.hidden = true;
      transcript.value = "";
      transcript.setCustomValidity("");
      const Recognition = window.SpeechRecognition ?? window.webkitSpeechRecognition;
      if (typeof Recognition !== "function") {
        finish("В этом браузере голосовой поиск недоступен. Введите запрос вручную.", false);
        return;
      }
      if (document.activeElement === retry) toggle.focus();
      retry.hidden = true;
      stop.hidden = false;
      status.textContent = "Запрашиваем доступ к микрофону…";
      try {
        const recognition = new Recognition();
        const attempt = { recognition };
        active = attempt;
        recognition.lang = "ru-RU";
        recognition.continuous = false;
        recognition.interimResults = false;
        recognition.maxAlternatives = 1;
        recognition.onstart = () => {
          if (active !== attempt) return;
          status.textContent = "Слушаю. Назовите товар или опишите задачу.";
          playSprite("wave");
        };
        recognition.onresult = (event) => {
          if (active !== attempt) return;
          const value = Array.from(event.results).filter((result) => result.isFinal)
            .map((result) => result[0]?.transcript).join(" ").trim().slice(0, transcript.maxLength);
          if (!value) return;
          transcript.value = value;
          review.hidden = false;
          status.textContent = "Проверьте запрос перед поиском.";
          playSprite("happy");
          if (document.activeElement === toggle || document.activeElement === stop) transcript.focus();
        };
        recognition.onerror = (event) => {
          if (active !== attempt) return;
          release(attempt);
          finish(Object.hasOwn(errors, event.error) ? errors[event.error] : failed);
        };
        recognition.onend = () => {
          if (active !== attempt) return;
          release(attempt);
          finish(errors["no-speech"]);
        };
        attempt.timer = setTimeout(() => {
          abort();
          finish("Время ожидания истекло. Повторите попытку или введите запрос вручную.");
        }, 25000);
        recognition.start();
      } catch (error) {
        if (active) release(active);
        finish(["NotAllowedError", "SecurityError"].includes(error?.name) ? errors["not-allowed"] : failed);
      }
    }

    toggle.hidden = false;
    toggle.addEventListener("click", () => {
      if (!panel.hidden) {
        closeVoice();
        return;
      }
      panel.hidden = false;
      toggle.setAttribute("aria-expanded", "true");
      toggleLabel.textContent = "Закрыть голосовой поиск";
      startVoice();
    });
    retry.addEventListener("click", startVoice);
    stop.addEventListener("click", () => {
      if (!active || stop.getAttribute("aria-disabled") === "true") return;
      status.textContent = "Обрабатываем речь…";
      stop.setAttribute("aria-disabled", "true");
      active.recognition.stop();
    });
    toggle.closest("aside").addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || panel.hidden) return;
      event.preventDefault();
      closeVoice();
      toggle.focus();
    });
    byId("voice-manual").addEventListener("click", () => {
      closeVoice();
      mount.dispatchEvent(new CustomEvent("softline:storefront-search"));
    });
    transcript.addEventListener("input", () => transcript.setCustomValidity(""));
    review.addEventListener("submit", (event) => {
      event.preventDefault();
      const query = transcript.value.trim();
      if (!query) {
        transcript.setCustomValidity("Введите запрос для поиска.");
        transcript.reportValidity();
        return;
      }
      closeVoice();
      mount.dispatchEvent(new CustomEvent("softline:storefront-search", { detail: { query } }));
    });
    window.addEventListener("pagehide", closeVoice);
  }

  bindVoice();
})();
