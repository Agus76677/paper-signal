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
    activeId: null,
    activeStars: 0,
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
  const soundToggle = document.querySelector("#sound-toggle");
  const figureDialog = document.querySelector("#figure-dialog");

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
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state.favorites)); }
    catch (_) { showToast("浏览器未允许持久保存，收藏仅本次有效"); }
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
    return ["☆ 0 星", "⭐ 1 星", "⭐⭐ 2 星", "⭐⭐⭐ GOLD"][Number(stars) || 0];
  }

  const focusNames = { pqc_hardware: "PQC · 硬件", pqc_theory: "PQC · 理论与算法", fhe_hardware: "FHE · 硬件", fhe_system: "FHE · 系统与算法" };

  function openFigure(paper) {
    const figure = paper.figure;
    document.querySelector("#figure-large").src = figure.path;
    document.querySelector("#figure-dialog-label").textContent = figure.label;
    document.querySelector("#figure-caption").textContent = figure.caption || "";
    document.querySelector("#figure-source").href = `${figure.source_url || paper.pdf_url}#page=${figure.page}`;
    figureDialog.showModal();
  }

  function createFigure(paper, index) {
    const figure = paper.figure || {};
    const wrapper = element("figure", "paper-figure");
    if (figure.status !== "available") {
      wrapper.classList.add("figure-unavailable");
      wrapper.append(element("span", "figure-label", "原文图表"));
      wrapper.append(element("p", "", figure.reason || "本期为旧版摘要归档，尚未提取图表"));
      return wrapper;
    }
    const button = element("button", "figure-open");
    button.type = "button";
    button.setAttribute("aria-label", "放大论文原图");
    const img = element("img", "");
    img.src = figure.path;
    img.alt = figure.caption || figure.label;
    img.width = figure.width;
    img.height = figure.height;
    img.loading = index === 0 ? "eager" : "lazy";
    img.decoding = "async";
    img.addEventListener("error", () => {
      button.replaceChildren(element("p", "", "图像暂未加载，可从 PDF 查看原图"));
      button.disabled = true;
    });
    button.append(img, element("span", "figure-zoom", "展开原图 ↗"));
    button.addEventListener("click", () => openFigure(paper));
    wrapper.append(button);
    wrapper.append(element("figcaption", "", `${figure.label} · 图源：作者原文`));
    return wrapper;
  }

  function createExperiments(paper) {
    const section = element("section", "experiment-panel");
    section.append(element("p", "section-kicker", "RESULTS / 实验与证据"));
    const scope = paper.focus === "pqc_theory" ? "理论与算法结果 · 非硬件实测"
      : paper.focus === "fhe_system" ? "软件 / 系统结果 · 非 FPGA / ASIC 实测"
      : "实现结果 · 器件、参数与测试条件见下方";
    section.append(element("p", "result-scope", scope));
    const rows = paper.experiments || [];
    if (!rows.length) {
      section.append(element("p", "evidence-empty", paper.experiment_status === "not_reported"
        ? "已读取原文，本次未提取到可逐字核验的实验数值。理论结论不等于 FPGA / ASIC 实测。"
        : "全文暂不可用，摘要也未提供可核验的实验数值。请从 PDF 查看实验部分。"));
    }
    rows.forEach((row) => {
      const item = element("div", "experiment-row");
      const head = element("div", "experiment-head");
      head.append(element("span", "", row.metric), element("strong", "", row.value));
      item.append(head);
      if (row.baseline) item.append(element("p", "experiment-baseline", `对照：${row.baseline}`));
      item.append(element("p", "experiment-conditions", `条件：${row.conditions || "原文片段未交代完整条件"}`));
      const evidence = element("details", "evidence-details");
      evidence.append(element("summary", "", row.page ? `核对证据 · PDF 第 ${row.page} 页` : "核对证据 · 原文摘要"));
      evidence.append(element("blockquote", "", row.evidence_quote));
      const link = element("a", "", "打开原文核对 ↗");
      link.href = row.page ? `${paper.pdf_url}#page=${row.page}` : paper.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      evidence.append(link);
      item.append(evidence);
      section.append(item);
    });
    if (paper.metrics) section.append(element("p", "evidence-limit", paper.metrics));
    return section;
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
    slide.dataset.stars = stars;
    const card = element("article", `paper-card star-${stars}`);
    const scrolling = element("div", "card-scroll");
    scrolling.tabIndex = 0;
    scrolling.setAttribute("aria-label", "卡片正文，向下滚动阅读完整解读");

    const rating = element("div", "rating-bar");
    const badge = element("span", "star-badge", starName(stars));
    badge.setAttribute("aria-label", `${stars} 星评级`);
    rating.append(badge, element("span", "focus-label", focusNames[paper.focus] || "研究速读"));
    card.append(rating);

    const meta = element("div", "card-meta");
    meta.append(element("span", "card-number", String(index + 1).padStart(2, "0")));
    meta.append(element("span", "card-venue", paper.venue || paper.source || "PREPRINT"));
    meta.append(element("span", "card-date", paper.published_date || "DATE PENDING"));
    scrolling.append(meta);

    scrolling.append(element("h2", "paper-title-zh", paper.title_zh || "中文标题待整理"));
    scrolling.append(element("h1", "paper-title", paper.title || "Untitled paper"));
    scrolling.append(createFigure(paper, index));
    if (paper.authors && paper.authors.length) {
      const shown = paper.authors.slice(0, 5).join(" · ");
      scrolling.append(element("p", "byline", shown + (paper.authors.length > 5 ? " · et al." : "")));
    }

    const tags = element("div", "tags");
    (paper.tags || []).slice(0, 3).forEach((tag) => tags.append(element("span", "tag", tag)));
    scrolling.append(tags);

    scrolling.append(element("p", "section-kicker", "THE PAPER / 论文解读"));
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
      scrolling.append(grid);
    }

    scrolling.append(createExperiments(paper));
    if (paper.hardware_note) {
      const hardware = element("section", "hardware-note");
      hardware.append(element("p", "section-kicker", "FOR HARDWARE / 硬件研究启发 · 模型解读"));
      hardware.append(element("p", "", paper.hardware_note));
      scrolling.append(hardware);
    }

    if (stars === 3) {
      const reason = element("div", "gold-reason");
      reason.append(element("strong", "", "WHY GOLD"));
      reason.append(document.createTextNode(paper.gold_reason || "达到出金标准，建议优先精读原文。"));
      scrolling.append(reason);
    }
    scrolling.append(element("p", "reading-end", "本篇读完 · 继续上滑切换下一篇"));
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
          figure: paper.figure,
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
        const id = visible.target.dataset.paperId;
        if (id !== state.activeId) {
          state.activeId = id;
          state.activeStars = Number(visible.target.dataset.stars);
          window.PaperAudio?.play(state.activeStars);
        }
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
    if (state.observer) state.observer.disconnect();
    if (state.goldObserver) state.goldObserver.disconnect();
    state.activeId = null;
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
      if (paper.figure && paper.figure.status === "available") {
        const thumb = element("img", "favorite-figure");
        thumb.src = paper.figure.path;
        thumb.alt = "已收藏论文的原图";
        thumb.loading = "lazy";
        item.append(thumb);
      }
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
  soundToggle.addEventListener("click", async () => {
    try {
      const enabled = await window.PaperAudio.toggle();
      soundToggle.textContent = enabled ? "音效 开" : "音效 关";
      soundToggle.setAttribute("aria-pressed", String(enabled));
      if (enabled) window.PaperAudio.play(state.activeStars || 1);
      showToast(enabled ? "一星轻敲 · 二星双音 · 三星金铃" : "已关闭音效");
    } catch (error) { showToast(error.message); }
  });
  document.querySelector("#figure-close").addEventListener("click", () => figureDialog.close());
  figureDialog.addEventListener("click", (event) => { if (event.target === figureDialog) figureDialog.close(); });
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
