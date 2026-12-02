(() => {
  "use strict";

  const STORAGE_KEY = "paper-signal:favorites:v1";
  const state = {
    index: null,
    issue: null,
    papers: [],
    signalOnly: false,
    favorites: loadFavorites(),
    observer: null,
    goldObserver: null,
    toastTimer: null,
  };

  const feed = document.querySelector("#feed");
  const issueSelect = document.querySelector("#issue-select");
  const progressText = document.querySelector("#progress-text");
  const progressBar = document.querySelector("#progress-bar");
  const signalOnly = document.querySelector("#signal-only");
  const favoritesOpen = document.querySelector("#favorites-open");
  const favoritesClose = document.querySelector("#favorites-close");
  const favoritesDrawer = document.querySelector("#favorites-drawer");
  const drawerBackdrop = document.querySelector("#drawer-backdrop");
  const favoritesList = document.querySelector("#favorites-list");
  const favoritesCount = document.querySelector("#favorites-count");
  const toast = document.querySelector("#toast");

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function loadFavorites() {
    try {
      const parsed = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch (_) {
      return {};
    }
  }

  function saveFavorites() {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state.favorites));
    renderFavorites();
  }

  function showToast(message) {
    toast.textContent = message;
    toast.classList.add("is-visible");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => toast.classList.remove("is-visible"), 1700);
  }

  async function copyText(text, success) {
    try {
      await navigator.clipboard.writeText(text);
    } catch (_) {
      const area = document.createElement("textarea");
      area.value = text;
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      document.execCommand("copy");
      area.remove();
    }
    showToast(success);
  }

  function paperId(paper) {
    return paper.id || `${paper.title}::${paper.published_date}`;
  }

  function starName(stars) {
    return ["○", "★", "★★", "★★★ GOLD"][Number(stars) || 0];
  }

  function createSignalCell(label, value) {
    const cell = element("div", "signal-cell");
    cell.append(element("p", "signal-label", label));
    cell.append(element("p", "signal-value", value || "摘要未给出"));
    return cell;
  }

  function actionButton(label, handler, className = "") {
    const button = element("button", `card-action ${className}`.trim(), label);
    button.type = "button";
    button.addEventListener("click", handler);
    return button;
  }

  function createCard(paper, index, total) {
    const slide = element("section", "paper-slide");
    slide.dataset.paperId = paperId(paper);
    const stars = Number(paper.stars) || 0;
    const card = element("article", `paper-card star-${stars}`);
    const scrolling = element("div", "card-scroll");

    const meta = element("div", "card-meta");
    meta.append(element("span", "card-number", String(index + 1).padStart(2, "0")));
    meta.append(element("span", "card-venue", paper.venue || paper.source || "PREPRINT"));
    meta.append(element("span", "card-date", paper.published_date || "DATE PENDING"));
    scrolling.append(meta);

    if (stars === 3) card.append(element("span", "gold-stamp", "★★★ GOLD"));
    scrolling.append(element("h1", "paper-title", paper.title || "Untitled paper"));
    scrolling.append(element("h2", "paper-title-zh", paper.title_zh || "中文标题待整理"));
    if (paper.authors && paper.authors.length) {
      const shown = paper.authors.slice(0, 5).join(" · ");
      scrolling.append(element("p", "byline", shown + (paper.authors.length > 5 ? " · et al." : "")));
    }

    const tags = element("div", "tags");
    (paper.tags || []).slice(0, 3).forEach((tag) => tags.append(element("span", "tag", tag)));
    scrolling.append(tags);

    if (paper.summary) scrolling.append(element("p", "summary", paper.summary));

    if (stars === 1 && paper.highlight) {
      const grid = element("div", "signal-grid");
      grid.style.gridTemplateColumns = "1fr";
      grid.append(createSignalCell("CORE NOTE", paper.highlight));
      scrolling.append(grid);
    }

    if (stars >= 2) {
      const grid = element("div", "signal-grid");
      grid.append(createSignalCell("痛点", paper.pain_point));
      grid.append(createSignalCell("创新", paper.innovation));
      grid.append(createSignalCell("指标", paper.metrics));
      scrolling.append(grid);
    }

    if (stars === 3) {
      const reason = element("div", "gold-reason");
      reason.append(element("strong", "", "WHY GOLD"));
      reason.append(document.createTextNode(paper.gold_reason || "达到出金标准，建议优先精读原文。"));
      scrolling.append(reason);
    }
    card.append(scrolling);

    const actions = element("footer", "card-actions");
    const sourceLink = element("a", "card-action", paper.pdf_url ? "阅读 PDF" : "阅读原文");
    sourceLink.href = paper.pdf_url || paper.url || "#";
    sourceLink.target = "_blank";
    sourceLink.rel = "noopener noreferrer";
    actions.append(sourceLink);
    actions.append(actionButton("复制标题", () => copyText(paper.title || "", "标题已复制")));
    actions.append(actionButton("BibTeX", () => copyText(paper.bibtex || paper.title || "", "BibTeX 已复制")));
    const saved = Boolean(state.favorites[paperId(paper)]);
    const favoriteButton = actionButton(saved ? "已收藏" : "收藏", () => {
      const id = paperId(paper);
      if (state.favorites[id]) {
        delete state.favorites[id];
        favoriteButton.textContent = "收藏";
        favoriteButton.classList.remove("is-saved");
        showToast("已移出收藏");
      } else {
        state.favorites[id] = {
          id,
          title: paper.title,
          title_zh: paper.title_zh,
          venue: paper.venue,
          date: paper.published_date,
          stars,
          url: paper.pdf_url || paper.url,
        };
        favoriteButton.textContent = "已收藏";
        favoriteButton.classList.add("is-saved");
        showToast("已存到本机收藏夹");
      }
      saveFavorites();
    }, saved ? "is-saved" : "");
    actions.append(favoriteButton);
    card.append(actions);
    slide.append(card);
    slide.setAttribute("aria-label", `第 ${index + 1} 篇，共 ${total} 篇：${paper.title}`);
    return slide;
  }

  function emptyState(kind = "empty") {
    const section = element("section", "empty-slide");
    section.append(element("span", "empty-kicker", kind === "filtered" ? "FILTERED ISSUE" : "QUIET ISSUE"));
    section.append(element("h1", "", kind === "filtered" ? "强信号暂时缺席。" : "今天没有新纸张落下。"));
    section.append(
      element(
        "p",
        "",
        kind === "filtered"
          ? "本期没有 2—3 星论文。关掉强信号筛选，仍可浏览完整日报。"
          : "严格时间窗里没有未推送的新论文。这里不会用旧文填满十张卡；可以从顶部日期切换往期。"
      )
    );
    if (kind === "filtered") {
      const button = element("button", "empty-button", "查看完整日报");
      button.type = "button";
      button.addEventListener("click", () => {
        signalOnly.checked = false;
        state.signalOnly = false;
        renderIssue();
      });
      section.append(button);
    } else if (state.index && state.index.issues && state.index.issues.length > 1) {
      const button = element("button", "empty-button", "翻看上一期");
      button.type = "button";
      button.addEventListener("click", () => {
        issueSelect.selectedIndex = Math.min(1, issueSelect.options.length - 1);
        issueSelect.dispatchEvent(new Event("change"));
      });
      section.append(button);
    }
    return section;
  }

  function setupObservers(slides) {
    if (state.observer) state.observer.disconnect();
    if (state.goldObserver) state.goldObserver.disconnect();
    state.observer = new IntersectionObserver(
      (entries) => {
        const visible = entries
          .filter((entry) => entry.isIntersecting)
          .sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
        if (!visible) return;
        const index = slides.indexOf(visible.target);
        if (index < 0) return;
        progressText.textContent = `${String(index + 1).padStart(2, "0")} / ${String(slides.length).padStart(2, "0")}`;
        progressBar.style.width = `${((index + 1) / slides.length) * 100}%`;
      },
      { root: feed, threshold: [0.55, 0.75] }
    );
    slides.forEach((slide) => state.observer.observe(slide));

    const goldCards = slides.map((slide) => slide.querySelector(".star-3")).filter(Boolean);
    if (goldCards.length) {
      const key = `paper-signal:gold-seen:${state.issue.date || "latest"}`;
      state.goldObserver = new IntersectionObserver(
        (entries) => {
          entries.forEach((entry) => {
            if (!entry.isIntersecting || localStorage.getItem(key)) return;
            entry.target.classList.add("gold-reveal");
            localStorage.setItem(key, "1");
            state.goldObserver.disconnect();
          });
        },
        { root: feed, threshold: 0.58 }
      );
      goldCards.forEach((card) => state.goldObserver.observe(card));
    }
  }

  function renderIssue() {
    const source = state.issue && Array.isArray(state.issue.papers) ? state.issue.papers : [];
    state.papers = state.signalOnly ? source.filter((paper) => Number(paper.stars) >= 2) : source;
    feed.replaceChildren();
    feed.scrollTop = 0;
    if (!state.papers.length) {
      feed.append(emptyState(state.signalOnly && source.length ? "filtered" : "empty"));
      progressText.textContent = "00 / 00";
      progressBar.style.width = "0";
      return;
    }
    const slides = state.papers.map((paper, index) => createCard(paper, index, state.papers.length));
    slides.forEach((slide) => feed.append(slide));
    setupObservers(slides);
    progressText.textContent = `01 / ${String(slides.length).padStart(2, "0")}`;
    progressBar.style.width = `${100 / slides.length}%`;
  }

  function renderFavorites() {
    const items = Object.values(state.favorites).sort((a, b) => String(b.date).localeCompare(String(a.date)));
    favoritesCount.textContent = String(items.length);
    favoritesList.replaceChildren();
    if (!items.length) {
      favoritesList.append(element("p", "drawer-empty", "收藏只保存在当前浏览器。看到值得回访的论文时，点卡片底部的“收藏”。"));
      return;
    }
    items.forEach((paper) => {
      const item = element("article", "favorite-item");
      item.append(element("p", "favorite-item-meta", `${starName(paper.stars)} · ${paper.venue || "PAPER"} · ${paper.date || ""}`));
      item.append(element("h3", "", paper.title));
      if (paper.title_zh) item.append(element("p", "", paper.title_zh));
      const actions = element("div", "favorite-item-actions");
      const link = element("a", "", "阅读");
      link.href = paper.url || "#";
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      actions.append(link);
      const remove = element("button", "", "移除");
      remove.type = "button";
      remove.addEventListener("click", () => {
        delete state.favorites[paper.id];
        saveFavorites();
        renderIssue();
      });
      actions.append(remove);
      item.append(actions);
      favoritesList.append(item);
    });
  }

  function openDrawer() {
    drawerBackdrop.hidden = false;
    favoritesDrawer.classList.add("is-open");
    favoritesDrawer.setAttribute("aria-hidden", "false");
    favoritesClose.focus();
  }

  function closeDrawer() {
    favoritesDrawer.classList.remove("is-open");
    favoritesDrawer.setAttribute("aria-hidden", "true");
    setTimeout(() => { drawerBackdrop.hidden = true; }, 260);
    favoritesOpen.focus();
  }

  async function loadIssue(path) {
    feed.innerHTML = '<section class="loading-state"><span class="loading-rule"></span><p>正在整理今日信号</p></section>';
    const response = await fetch(path, { cache: "no-store" });
    if (!response.ok) throw new Error(`日报读取失败（HTTP ${response.status}）`);
    state.issue = await response.json();
    renderIssue();
  }

  function populateIssueSelect(index) {
    issueSelect.replaceChildren();
    const issues = Array.isArray(index.issues) ? index.issues : [];
    if (!issues.length) {
      const option = element("option", "", "尚无日报");
      option.value = "data/latest.json";
      issueSelect.append(option);
      return;
    }
    issues.forEach((issue) => {
      const option = element("option", "", `${issue.date} · ${issue.count}`);
      option.value = issue.path;
      issueSelect.append(option);
    });
  }

  async function start() {
    renderFavorites();
    try {
      const indexResponse = await fetch("data/index.json", { cache: "no-store" });
      if (!indexResponse.ok) throw new Error(`目录读取失败（HTTP ${indexResponse.status}）`);
      state.index = await indexResponse.json();
      populateIssueSelect(state.index);
      const path = issueSelect.value || "data/latest.json";
      await loadIssue(path);
    } catch (error) {
      feed.replaceChildren();
      const failed = emptyState();
      failed.querySelector("h1").textContent = "日报暂时无法展开。";
      failed.querySelector("p").textContent = `${error.message}。请确认通过 HTTP 服务访问，而不是直接双击 index.html。`;
      feed.append(failed);
    }
  }

  issueSelect.addEventListener("change", () => loadIssue(issueSelect.value).catch((error) => showToast(error.message)));
  signalOnly.addEventListener("change", () => {
    state.signalOnly = signalOnly.checked;
    renderIssue();
  });
  favoritesOpen.addEventListener("click", openDrawer);
  favoritesClose.addEventListener("click", closeDrawer);
  drawerBackdrop.addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && favoritesDrawer.classList.contains("is-open")) closeDrawer();
  });
  document.querySelector(".wordmark").addEventListener("click", (event) => {
    event.preventDefault();
    feed.scrollTo({ top: 0, behavior: "smooth" });
  });

  start();
})();
