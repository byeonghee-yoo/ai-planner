"use strict";

// 수업 녹음 복습 화면. API 키는 서버에만 있고, 화면은 Flask API만 호출합니다.
(() => {
  const el = (id) => document.getElementById(id);
  const statusBox = el("lectureStatus");
  const statusText = el("lectureStatusText");
  const errorBox = el("lectureError");
  const detail = el("lectureDetail");

  const setStatus = (message) => { statusText.textContent = message || ""; statusBox.hidden = !message; };
  const setError = (message) => { errorBox.textContent = message || ""; errorBox.hidden = !message; };

  function errorFrom(status, data) {
    if (status === 401) { location.href = "/login"; return "로그인이 필요해요."; }
    if (status === 413) return "파일이 너무 커요. 25MB 이하 녹음 파일만 올릴 수 있어요.";
    return (data && data.error) || `요청에 실패했어요. (${status})`;
  }

  async function postJSON(path) {
    let response;
    try {
      response = await fetch(path, { method: "POST" });
    } catch {
      throw new Error("서버에 연결할 수 없어요. Flask 서버가 실행 중인지 확인해 주세요.");
    }
    const data = await response.json().catch(() => null);
    if (!response.ok) throw new Error(errorFrom(response.status, data));
    return data;
  }

  // 파일 업로드는 XMLHttpRequest로 보내 업로드 진행률을 보여줍니다.
  function uploadAudio(formData) {
    const converting = "음성을 텍스트로 변환하는 중… (수업 길이에 따라 몇 분 걸릴 수 있어요)";
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/lectures");
      xhr.responseType = "json";
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable) {
          const pct = Math.round((event.loaded / event.total) * 100);
          setStatus(pct < 100 ? `파일 올리는 중… ${pct}%` : converting);
        }
      };
      xhr.upload.onload = () => setStatus(converting);
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300 && xhr.response) resolve(xhr.response);
        else reject(new Error(errorFrom(xhr.status, xhr.response)));
      };
      xhr.onerror = () => reject(new Error("서버에 연결할 수 없어요. Flask 서버가 실행 중인지 확인해 주세요."));
      xhr.send(formData);
    });
  }

  // 요약 → 강의 자료 보강을 차례로 실행합니다. 보강이 실패해도 요약은 저장돼 있습니다.
  async function summarizeAndEnrich(noteId, { skipSummary = false } = {}) {
    if (!skipSummary) {
      setStatus("녹취록으로 수업 요약을 만드는 중…");
      await postJSON(`/api/lectures/${noteId}/summary`);
    }
    setStatus("내 강의 자료에서 관련 내용을 찾아 설명을 보강하는 중…");
    try {
      await postJSON(`/api/lectures/${noteId}/enrich`);
    } catch (error) {
      sessionStorage.setItem("lectureNotice", `요약은 저장했지만 강의 자료 보강은 하지 못했어요. ${error.message}`);
    }
  }

  // ----- 상세 화면: 재생 위치 이동, 다시 만들기 -----
  if (detail) {
    const noteId = Number(detail.dataset.noteId);
    const player = el("player");
    const notice = sessionStorage.getItem("lectureNotice");
    if (notice) { setError(notice); sessionStorage.removeItem("lectureNotice"); }

    document.addEventListener("click", (event) => {
      const chip = event.target.closest("[data-seek]");
      if (!chip) return;
      if (!player) { setError("원본 녹음 파일이 삭제되어 재생할 수 없어요."); return; }
      player.currentTime = Number(chip.dataset.seek);
      player.play().catch(() => {});
      player.scrollIntoView({ behavior: "smooth", block: "center" });
    });

    // 재생 중인 녹취록 구간을 강조합니다.
    const rows = [...document.querySelectorAll("#segments li")];

    // 자료 검색·AI 튜터의 출처 링크(?t=초)로 들어오면 그 구간을 강조하고 재생 위치를 맞춥니다.
    const jump = Number(new URLSearchParams(location.search).get("t"));
    if (new URLSearchParams(location.search).has("t") && Number.isFinite(jump)) {
      const row = rows.find((r) => jump >= Number(r.dataset.start) - 0.01 && jump < Number(r.dataset.end)) || rows.find((r) => Number(r.dataset.start) >= jump);
      if (row) {
        row.classList.add("playing", "jumped");
        row.scrollIntoView({ block: "center" });
      }
      if (player) {
        const seek = () => { player.currentTime = jump; };
        if (player.readyState >= 1) seek(); else player.addEventListener("loadedmetadata", seek, { once: true });
      }
    }
    if (player && rows.length) {
      player.addEventListener("timeupdate", () => {
        const t = player.currentTime;
        rows.forEach((row) => row.classList.toggle("playing", t >= Number(row.dataset.start) && t < Number(row.dataset.end)));
      });
    }

    const run = async (button, options) => {
      setError("");
      document.querySelectorAll("#retrySummary, #retryEnrich").forEach((b) => { b.disabled = true; });
      try {
        await summarizeAndEnrich(noteId, options);
        location.reload();
      } catch (error) {
        setStatus("");
        setError(`요약을 만들지 못했어요. ${error.message}`);
        document.querySelectorAll("#retrySummary, #retryEnrich").forEach((b) => { b.disabled = false; });
      }
    };
    el("retrySummary")?.addEventListener("click", (e) => run(e.target));
    el("retryEnrich")?.addEventListener("click", (e) => run(e.target, { skipSummary: true }));
    return;
  }

  // ----- 업로드 화면 -----
  const form = el("lectureForm");
  if (!form) return;
  const extensions = form.dataset.extensions.split(",");
  const maxBytes = Number(form.dataset.maxBytes);

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    setError("");
    const file = form.elements.file.files[0];
    // 서버에서도 같은 검사를 하지만, 큰 파일을 올리기 전에 미리 알려줍니다.
    if (!file) return setError("녹음 파일을 선택해 주세요.");
    const ext = file.name.includes(".") ? file.name.split(".").pop().toLowerCase() : "";
    if (!extensions.includes(ext)) return setError(`지원하지 않는 파일 형식이에요. ${extensions.join(", ")} 파일만 올릴 수 있어요.`);
    if (file.size === 0) return setError("빈 파일이에요. 녹음이 제대로 저장됐는지 확인해 주세요.");
    if (file.size > maxBytes) return setError(`파일이 너무 커요. ${Math.round(maxBytes / 1048576)}MB 이하만 올릴 수 있어요. 녹음을 나누거나 mp3·m4a처럼 압축된 형식으로 바꿔 올려 주세요.`);
    if (!form.elements.consent.checked) return setError("녹음 파일이 외부 AI API로 전송된다는 안내를 확인하고 동의에 체크해 주세요.");

    // FormData는 fieldset을 비활성화하기 전에 만들어야 합니다.
    // 비활성화된 fieldset 안의 입력(file·title·consent)은 FormData에서 빠지기 때문입니다.
    const formData = new FormData(form);
    const fieldset = el("lectureFieldset");
    fieldset.disabled = true;
    setStatus("파일 올리는 중… 0%");
    let note = null;
    try {
      note = await uploadAudio(formData);
      await summarizeAndEnrich(note.id);
      location.href = `/lectures/${note.id}`;
    } catch (error) {
      setStatus("");
      if (note) {
        // 녹취록은 저장됐으므로 상세 화면에서 다시 시도할 수 있게 안내합니다.
        sessionStorage.setItem("lectureNotice", `녹취록은 저장했지만 요약을 만들지 못했어요. ${error.message} ‘요약 만들기’로 다시 시도해 주세요.`);
        location.href = `/lectures/${note.id}`;
        return;
      }
      setError(error.message);
      fieldset.disabled = false;
    }
  });
})();
