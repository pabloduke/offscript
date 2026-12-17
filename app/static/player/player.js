(() => {
  const clock = seconds => {
    const minutes = Math.floor(seconds / 60);
    const remainder = Math.floor(seconds % 60);
    return [minutes, remainder].map(n => String(n).padStart(2, "0")).join(":");
  };

  async function request(url, options) {
    const response = await fetch(url, options);
    if (!response.ok) throw new Error("HTTP " + response.status);
    return response.json();
  }

  function mount(root) {
    const find = selector => root.querySelector(selector);
    const emit = (name, detail) => root.dispatchEvent(new CustomEvent(name, { detail, bubbles: true }));
    const video = find("video");
    const form = find("form");
    const input = find("textarea");
    const save = find("[type=submit]");
    const pin = find("[data-pin]");
    const prompt = pin.textContent;
    const list = find("[data-notes]");
    const message = find("[data-list-message]");
    const saveError = find("[data-save-error]");
    const url = "/api/v1/cuts/" + root.dataset.cutId;
    let cut;
    let captured = null;
    let notes;

    function frameNow() {
      // Playback can end at exactly duration, one frame past the last valid index.
      const frame = Math.floor(video.currentTime * cut.fps_num / cut.fps_den);
      return Math.max(0, Math.min(cut.total_frames - 1, frame));
    }

    function secondsAt(frame) {
      return frame * cut.fps_den / cut.fps_num;
    }

    function stamp(frame) {
      return clock(secondsAt(frame)) + " · Frame " + frame;
    }

    function showPosition() {
      find("[data-position]").textContent = stamp(frameNow());
    }

    function renderNotes() {
      notes.sort((a, b) => a.at_frame - b.at_frame || a.id - b.id);
      list.replaceChildren();
      find("[data-count]").textContent = notes.length;
      message.textContent = notes.length ? "" : "No notes yet.";
      for (const note of notes) {
        const item = document.createElement("li");
        const button = document.createElement("button");
        const time = document.createElement("strong");
        button.type = "button";
        button.dataset.noteId = note.id;
        time.className = "stamp";
        time.textContent = stamp(note.at_frame) + (note.status === "resolved" ? " · Resolved" : "");
        button.append(time, note.body);
        button.addEventListener("click", () => {
          video.pause();
          video.currentTime = secondsAt(note.at_frame);
        });
        item.append(button);
        list.append(item);
      }
    }

    function clearPin() {
      captured = null;
      delete pin.dataset.frame;
      pin.textContent = prompt;
    }

    input.addEventListener("input", () => {
      saveError.textContent = "";
      if (!input.value.length) {
        clearPin();
      } else if (captured === null) {
        captured = frameNow();
        pin.dataset.frame = captured;
        pin.textContent = stamp(captured);
      }
      save.disabled = !input.value.trim();
    });

    form.addEventListener("submit", async event => {
      event.preventDefault();
      if (captured === null || !input.value.trim() || save.disabled) return;
      input.readOnly = true;
      save.disabled = true;
      saveError.textContent = "";
      try {
        const note = await request(url + "/notes", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ at_frame: captured, body: input.value }),
        });
        notes.push(note);
        renderNotes();
        input.value = "";
        clearPin();
        emit("note:saved", note);
      } catch {
        saveError.textContent = "Couldn’t save. Try again.";
        save.disabled = false;
      } finally {
        input.readOnly = false;
        input.focus();
      }
    });

    async function load() {
      try {
        cut = await request(url);
      } catch {
        message.textContent = "Couldn’t load this cut. Reload to try again.";
        return;
      }
      const mediaError = find("[data-media-error]");
      video.addEventListener("error", () => {
        mediaError.textContent = "This cut’s media is unavailable.";
        input.disabled = true;
        save.disabled = true;
      });
      function enableWriting() {
        input.disabled = !notes || !video.readyState || !!video.error;
      }
      video.addEventListener("loadedmetadata", () => {
        showPosition();
        enableWriting();
      });
      video.addEventListener("timeupdate", showPosition);
      find("[data-rate]").textContent = cut.fps_num + "/" + cut.fps_den + " fps";
      video.src = cut.media_url;
      try {
        notes = await request(url + "/notes");
        renderNotes();
        emit("notes:loaded", [...notes]);
        enableWriting();
      } catch {
        message.textContent = "Couldn’t load notes. Reload to try again.";
      }
    }

    load();
  }

  customElements.define("os-player", class extends HTMLElement {
    connectedCallback() {
      if (this.mounted) return;
      this.mounted = true;
      mount(this);
    }
  });
})();
