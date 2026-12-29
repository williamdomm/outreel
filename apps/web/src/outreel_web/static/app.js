// Small helpers; every page also works as plain forms.
"use strict";

// Ask before anything that is paid, replaced or closed.
document.addEventListener("submit", (event) => {
  const asked = event.submitter?.dataset.confirm ?? event.target.dataset.confirm;
  if (asked && !window.confirm(asked)) event.preventDefault();
});

// Follow a running job, then show the page it belongs to.
const jobBox = document.querySelector("[data-job]");
const pageTitle = document.title;
if (sessionStorage.getItem("finished") && document.hidden) {
  document.title = `✓ ${pageTitle}`; // until the operator comes back to this tab
  document.addEventListener("visibilitychange", () => { document.title = pageTitle; }, { once: true });
}
sessionStorage.removeItem("finished");
if (jobBox) {
  const showStep = () => {
    const step = jobBox.querySelector("[data-step]")?.dataset.step;
    document.title = `${step ? `(${step})` : "…"} ${pageTitle}`;
  };
  showStep();
  const poll = async () => {
    try {
      const answer = await fetch(`/jobs/${jobBox.dataset.job}`);
      const next = answer.headers.get("X-Outreel-Next");
      if (answer.status === 404 || next) {
        sessionStorage.setItem("finished", "1");
        const url = new URL(next ?? location.href, location.href);
        if (url.pathname === location.pathname) {
          history.replaceState(null, "", url);
          location.reload();
        } else location.assign(url);
        return;
      }
      if (answer.ok) {
        jobBox.innerHTML = await answer.text();
        showStep();
      }
    } catch { /* the server may be restarting; ask again */ }
    setTimeout(poll, 1000);
  };
  setTimeout(poll, 700);
}

// A list with running jobs is loaded again until they are finished.
if (document.querySelector("[data-refresh]")) setTimeout(() => location.reload(), 4000);

document.querySelectorAll("[data-copy]").forEach((button) => {
  button.addEventListener("click", async () => {
    await navigator.clipboard.writeText(document.getElementById(button.dataset.copy).textContent);
    button.textContent = button.dataset.done;
  });
});

const editor = document.getElementById("editor");
if (editor) {
  const list = editor.querySelector(".scenes");
  const media = [...document.querySelectorAll("#media .thumb")];
  const { wps, gap, max, seconds, over } = editor.dataset;
  let changed = false;

  const count = () => {
    const speed = wps * (1 + parseInt(editor.elements.rate.value, 10) / 100);
    let total = 0;
    const scenes = [...list.children];
    scenes.forEach((scene, index) => {
      const words = scene.querySelector("textarea").value.split(/\s+/).filter(Boolean).length;
      const length = words / speed + Number(gap);
      total += length;
      scene.querySelector("output").textContent = `${Math.round(length)} s`;
      scene.querySelector("[data-move='-1']").disabled = index === 0;
      scene.querySelector("[data-move='1']").disabled = index === scenes.length - 1;
      scene.querySelector("[data-remove]").disabled = scenes.length === 1;
    });
    const limit = Number(editor.elements.platform?.selectedOptions[0].dataset.limit ?? Infinity);
    const sum = document.getElementById("total");
    sum.textContent = (total > limit ? over : seconds)
      .replace("{n}", Math.round(total)).replace("{limit}", limit);
    sum.classList.toggle("over", total > limit);
    editor.querySelectorAll("[data-add], [data-duplicate]").forEach((button) => {
      button.disabled = scenes.length >= max;
    });
  };
  const touched = () => { changed = true; count(); };

  editor.addEventListener("input", touched);
  editor.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    const scene = button?.closest(".scene");
    if (!button || button.type !== "button") return;
    if ("listen" in button.dataset) return;
    if ("add" in button.dataset) {
      list.append(document.getElementById("empty-scene").content.cloneNode(true));
      list.lastElementChild.querySelector("textarea").focus();
    } else if ("duplicate" in button.dataset) {
      const copy = scene.cloneNode(true); // without what was typed into the text area
      copy.querySelector("textarea").value = scene.querySelector("textarea").value;
      copy.querySelector("[name=headline]").value = scene.querySelector("[name=headline]").value;
      scene.after(copy);
      copy.querySelector("textarea").focus();
    } else if ("remove" in button.dataset) scene.remove();
    else if (button.dataset.move === "-1") scene.previousElementSibling?.before(scene);
    else if (button.dataset.move === "1") scene.nextElementSibling?.after(scene);
    else if ("nextImage" in button.dataset && media.length) {
      const field = scene.querySelector("[name=image]");
      field.value = (Number(field.value) + 1) % media.length;
      button.replaceChildren(media[field.value].firstElementChild.cloneNode(true));
    }
    touched();
  });
  const listen = editor.querySelector("[data-listen]");
  listen.addEventListener("click", async () => {
    const { voice, rate } = editor.elements;
    const said = listen.nextElementSibling;
    said.textContent = listen.dataset.wait;
    listen.disabled = true;
    const query = new URLSearchParams({ voice: voice.value, rate: rate.value });
    try {
      await new Audio(`/videos/voice-sample?${query}`).play();
      said.textContent = "";
    } catch { said.textContent = listen.dataset.failed; }
    listen.disabled = false;
  });
  document.addEventListener("keydown", (event) => {
    if (!(event.ctrlKey || event.metaKey) || event.altKey || event.key.toLowerCase() !== "s") return;
    event.preventDefault();
    editor.requestSubmit(editor.querySelector("[value=save]"));
  });
  editor.addEventListener("submit", () => { changed = false; });
  window.addEventListener("beforeunload", (event) => { if (changed) event.preventDefault(); });
  count();
}
