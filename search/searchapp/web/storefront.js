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

})();