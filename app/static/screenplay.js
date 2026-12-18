(() => {
  const video = document.querySelector("[data-player] video");
  const follow = document.querySelector("#follow");
  const shots = Array.from(document.querySelectorAll(".shot"));
  let active;
  function sync() {
    const t = video.currentTime;
    const shot = shots.find(el => +el.dataset.seek <= t && t < +el.dataset.end);
    if (active === shot) return;
    active?.removeAttribute("aria-current");
    active = shot;
    if (!shot) return;
    shot.setAttribute("aria-current", "true");
    if (follow.checked) shot.parentElement.scrollTop = shot.offsetTop;
  }
  for (const target of document.querySelectorAll("[data-seek]")) {
    target.addEventListener("click", () => {
      video.pause();
      video.currentTime = Number(target.dataset.seek);
      sync();
    });
  }
  follow.addEventListener("change", () => {
    if (follow.checked && active) active.parentElement.scrollTop = active.offsetTop;
  });
  for (const event of ["timeupdate", "seeked", "loadedmetadata"]) video.addEventListener(event, sync);
  sync();
})();
