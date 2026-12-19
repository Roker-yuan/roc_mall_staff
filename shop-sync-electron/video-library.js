// Local view controls only. Project and export operations stay with the editor.
(() => {
  const stages = new Map([
    ["script", "脚本"], ["assets", "素材"], ["video", "视频制作"], ["export", "已完成"],
  ]);
  const controls = document.createElement("div");
  controls.className = "zh-library-controls";
  const stage = document.createElement("select");
  stage.setAttribute("aria-label", "按制作阶段筛选");
  stage.add(new Option("全部阶段", ""));
  for (const [value, name] of stages) stage.add(new Option(name, value));
  const search = document.createElement("input");
  search.type = "search";
  search.placeholder = "搜索作品名称或标签";
  search.setAttribute("aria-label", search.placeholder);
  const summary = document.createElement("span");
  summary.setAttribute("role", "status");
  const reset = document.createElement("button");
  reset.type = "button";
  reset.textContent = "清除筛选";
  controls.append(stage, search, summary, reset);

  let toolbar;
  let projects;
  let cards = [];
  function filter() {
    const query = search.value.trim().toLowerCase();
    let count = 0;
    for (const card of cards) {
      const visible = projects
        ? !stage.value || card.dataset.zhStep === stage.value
        : card.textContent.toLowerCase().includes(query);
      card.toggleAttribute("data-zh-filtered", !visible);
      if (visible) count++;
    }
    const active = projects ? stage.value : query;
    reset.hidden = !active;
    const message = active && !count ? "没有匹配结果" : count + (projects ? " 个项目" : " 个作品");
    if (summary.textContent !== message) summary.textContent = message;
  }
  stage.onchange = search.oninput = filter;
  reset.onclick = () => {
    stage.value = search.value = "";
    filter();
    (projects ? stage : search).focus();
  };

  function sync() {
    if (location.pathname !== "/projects") {
      if (toolbar) {
        controls.remove();
        toolbar = null;
        cards = [];
      }
      return;
    }
    const main = document.querySelector(".grid-bg main");
    const bar = main?.children[1];
    if (!bar || bar.querySelectorAll(":scope > div:first-child > button").length !== 2) return;
    const inProjects = !!bar.querySelector(":scope > input");
    const next = Array.from(main.querySelectorAll('.grid > .glass-card[data-slot="card"]'));
    if (toolbar !== bar || projects !== inProjects) {
      toolbar = bar;
      projects = inProjects;
      stage.value = search.value = "";
      stage.hidden = !projects;
      search.hidden = projects;
    }
    cards = next;
    if (!cards.length) {
      controls.remove();
      return;
    }
    for (const card of cards) {
      const link = card.querySelector('a[href^="/project/"]');
      const step = link?.pathname.split("/").pop();
      if (!stages.has(step)) continue;
      if (card.dataset.zhStep !== step) card.dataset.zhStep = step;
      if (projects && !link.querySelector(".zh-resume")) {
        const action = document.createElement("span");
        action.className = "zh-resume";
        action.textContent = step === "export" ? "查看成片 →" : "继续编辑 →";
        link.append(action);
      }
    }
    if (controls.parentNode !== bar) bar.append(controls);
    filter();
  }
  // The editor changes views and replaces results without reloading the frame.
  const observer = new MutationObserver(sync);
  function observe() {
    observer.observe(document.body, { childList: true, subtree: true, characterData: true });
    sync();
  }
  window.addEventListener("pagehide", () => observer.disconnect());
  window.addEventListener("pageshow", observe);
  observe();
})();
