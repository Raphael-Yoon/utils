/**
 * 바람길 (Baramgil) - Home Exercise Breath & Tempo Guide Controller
 * - 종목 1: 스쿼트 (90° 2cm 펄스 홀드 / 일반 템포 스쿼트)
 * - 종목 2: 카프 레이즈 (식후 혈당 방어 종아리 올리기)
 * - 발살바 호흡 방지 음성(Web Speech API) 및 합성 효과음(Web Audio API)
 * - 완료 시 /api/squat/complete 자동 저장 & 대시보드 요일 카드·운동기록부 실시간 반영
 */

(() => {
  "use strict";

  const STORAGE_KEY = "baramgil_home_guide_config_v3";
  const RING_CIRCUMFERENCE = 2 * Math.PI * 104; // r = 104 => ~653.45

  const PRESETS = {
    // Squat presets
    pulse90:       { exercise: "squat", mode: "pulse",    sets: 6, reps: 6,  downSec: 3, holdSec: 2, upSec: 2, restSec: 30 },
    standard:      { exercise: "squat", mode: "standard", sets: 3, reps: 12, downSec: 3, holdSec: 1, upSec: 2, restSec: 60 },
    chair:         { exercise: "squat", mode: "standard", sets: 2, reps: 10, downSec: 3, holdSec: 1, upSec: 2, restSec: 60 },
    // Calf raise presets (upSec = 올림, holdSec = 최상단 정지, downSec = 천천히 내림)
    calf_standard: { exercise: "calf",  mode: "calf",     sets: 3, reps: 15, downSec: 3, holdSec: 1, upSec: 2, restSec: 30 },
    calf_focus:    { exercise: "calf",  mode: "calf",     sets: 3, reps: 20, downSec: 3, holdSec: 1, upSec: 2, restSec: 30 },
  };

  const LIMITS = {
    sets:    { min: 1,  max: 10 },
    reps:    { min: 3,  max: 30 },
    downSec: { min: 1,  max: 6 },
    holdSec: { min: 0,  max: 5 },
    upSec:   { min: 1,  max: 5 },
    restSec: { min: 10, max: 120 },
  };

  const KOREAN_COUNTS = [
    "", "하나", "둘", "셋", "넷", "다섯", "여섯", "일곱", "여덟", "아홉", "열",
    "열하나", "열둘", "열셋", "열넷", "열다섯", "열여섯", "열일곱", "열여덟", "열아홉", "스물",
    "스물하나", "스물둘", "스물셋", "스물넷", "스물다섯", "스물여섯", "스물일곱", "스물여덟", "스물아홉", "서른"
  ];

  // Saved per-exercise config so switching tabs remembers each exercise's preferences
  let savedStore = loadStore();
  let config = { ...savedStore[savedStore.activeExercise || "squat"] };
  let audioPrefs = { voice: false, beep: true };
  let state = {
    status: "idle", // idle | running | paused | done
    phase: "idle",  // idle | ready | down | hold | up | pulse-up | pulse-down | rest | done
    currentSet: 1,
    currentRep: 0,
    phaseDurationMs: 0,
    phaseRemainingMs: 0,
    lastTickTs: null,
    lastSpokenSec: null,
    totalElapsedMs: 0,
  };

  let rafId = null;
  let audioCtx = null;
  let wakeLock = null;
  let lastSavedLogId = null;

  // DOM References
  const el = {
    stage: document.getElementById("coaching-stage"),
    headerTitle: document.getElementById("header-title"),
    modeChip: document.getElementById("mode-chip"),
    displaySet: document.getElementById("display-set"),
    displayTotalSets: document.getElementById("display-total-sets"),
    displayRep: document.getElementById("display-rep"),
    displayTotalReps: document.getElementById("display-total-reps"),
    setDots: document.getElementById("set-dots"),
    ringFill: document.getElementById("ring-fill"),
    phaseBadge: document.getElementById("phase-badge"),
    phaseTimer: document.getElementById("phase-timer"),
    breathCue: document.getElementById("breath-cue"),
    restActions: document.getElementById("rest-actions"),
    btnRestPlus15: document.getElementById("btn-rest-plus15"),
    btnRestSkip: document.getElementById("btn-rest-skip"),
    doneSummary: document.getElementById("done-summary"),
    doneSets: document.getElementById("done-sets"),
    doneReps: document.getElementById("done-reps"),
    doneElapsed: document.getElementById("done-elapsed"),
    doneTip: document.getElementById("done-tip"),
    doneSaveStatus: document.getElementById("done-save-status"),
    btnUndoSave: document.getElementById("btn-undo-save"),
    btnStartPause: document.getElementById("btn-start-pause"),
    btnReset: document.getElementById("btn-reset"),
    btnToggleVoice: document.getElementById("btn-toggle-voice"),
    btnToggleBeep: document.getElementById("btn-toggle-beep"),
    btnToggleSettings: document.getElementById("btn-toggle-settings"),
    steppersPanel: document.getElementById("steppers-panel"),
    settingsTitle: document.getElementById("settings-title"),
    settingsSummary: document.getElementById("settings-summary-text"),
    presetsSquat: document.getElementById("presets-squat"),
    presetsCalf: document.getElementById("presets-calf"),
    safetySquat: document.getElementById("safety-squat"),
    safetyCalf: document.getElementById("safety-calf"),
    progressLabel: document.getElementById("session-progress-label"),
    elapsedLabel: document.getElementById("session-elapsed-label"),
    progressBar: document.getElementById("session-progress-bar"),
    lblReps: document.getElementById("lbl-reps"),
    lblDownSec: document.getElementById("lbl-downSec"),
    lblHoldSec: document.getElementById("lbl-holdSec"),
    lblUpSec: document.getElementById("lbl-upSec"),
    // SVG Figure parts
    figHead: document.getElementById("fig-head"),
    figTorso: document.getElementById("fig-torso"),
    figArm: document.getElementById("fig-arm"),
    figThigh: document.getElementById("fig-thigh"),
    figShin: document.getElementById("fig-shin"),
    figFoot: document.getElementById("fig-foot"),
  };

  /* -------------------- Config Persistence -------------------- */
  function loadStore() {
    const defaults = {
      activeExercise: "squat",
      squat: { ...PRESETS.pulse90 },
      calf:  { ...PRESETS.calf_standard },
    };
    try {
      const saved = JSON.parse(localStorage.getItem(STORAGE_KEY));
      if (saved && typeof saved === "object") {
        return {
          activeExercise: saved.activeExercise === "calf" ? "calf" : "squat",
          squat: { ...defaults.squat, ...(saved.squat || {}) },
          calf:  { ...defaults.calf,  ...(saved.calf  || {}) },
        };
      }
    } catch (_) { /* ignore */ }
    return defaults;
  }

  function saveConfig() {
    savedStore.activeExercise = config.exercise;
    savedStore[config.exercise] = { ...config };
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(savedStore));
    } catch (_) { /* ignore */ }
  }

  /* -------------------- Audio Engine (Web Audio + Speech) -------------------- */
  function ensureAudioContext() {
    if (!audioCtx) {
      const AudioContextClass = window.AudioContext || window.webkitAudioContext;
      if (AudioContextClass) {
        audioCtx = new AudioContextClass();
      }
    }
    if (audioCtx && audioCtx.state === "suspended") {
      audioCtx.resume().catch(() => {});
    }
  }

  function playTone(freq, durationSec, type = "sine", gainVal = 0.16, delaySec = 0) {
    if (!audioPrefs.beep) return;
    ensureAudioContext();
    if (!audioCtx) return;

    const now = audioCtx.currentTime + delaySec;
    const osc = audioCtx.createOscillator();
    const gain = audioCtx.createGain();
    osc.type = type;
    osc.frequency.setValueAtTime(freq, now);

    gain.gain.setValueAtTime(0.001, now);
    gain.gain.exponentialRampToValueAtTime(gainVal, now + 0.015);
    gain.gain.exponentialRampToValueAtTime(0.001, now + durationSec);

    osc.connect(gain);
    gain.connect(audioCtx.destination);
    osc.start(now);
    osc.stop(now + durationSec + 0.02);
  }

  const SFX = {
    tick: () => playTone(520, 0.08, "sine", 0.12),
    down: () => playTone(360, 0.18, "sine", 0.15),
    hold: () => playTone(440, 0.10, "triangle", 0.11),
    pulseUp: () => playTone(620, 0.13, "sine", 0.15),
    pulseDown: () => playTone(440, 0.13, "sine", 0.14),
    up: () => {
      playTone(523.25, 0.12, "sine", 0.15, 0);
      playTone(659.25, 0.16, "sine", 0.16, 0.08);
    },
    setComplete: () => {
      playTone(523.25, 0.14, "triangle", 0.16, 0);
      playTone(659.25, 0.14, "triangle", 0.16, 0.12);
      playTone(783.99, 0.24, "triangle", 0.18, 0.24);
    },
    allDone: () => {
      playTone(523.25, 0.15, "triangle", 0.18, 0);
      playTone(659.25, 0.15, "triangle", 0.18, 0.13);
      playTone(783.99, 0.15, "triangle", 0.18, 0.26);
      playTone(1046.5, 0.35, "triangle", 0.20, 0.39);
    },
  };

  function speak(text, rate = 1.1) {
    if (!audioPrefs.voice) return;
    if (!("speechSynthesis" in window)) return;
    try {
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(text);
      utter.lang = "ko-KR";
      utter.rate = rate;
      utter.pitch = 1.0;
      window.speechSynthesis.speak(utter);
    } catch (_) { /* ignore */ }
  }

  /* -------------------- Screen Wake Lock -------------------- */
  async function requestWakeLock() {
    if (!("wakeLock" in navigator)) return;
    try {
      if (!wakeLock) {
        wakeLock = await navigator.wakeLock.request("screen");
        wakeLock.addEventListener("release", () => { wakeLock = null; });
      }
    } catch (_) { /* ignore */ }
  }

  function releaseWakeLock() {
    if (wakeLock) {
      wakeLock.release().catch(() => {});
      wakeLock = null;
    }
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && state.status === "running") {
      requestWakeLock();
    }
  });

  /* -------------------- Exercise Figure Pose Interpolation -------------------- */
  // Squat pose: depth 0 = standing, 1 = 90-degree squat
  function renderSquatFigure(depth) {
    const t = Math.max(0, Math.min(1, depth));
    const lerp = (a, b) => a + (b - a) * t;

    const headX = lerp(44, 49);
    const headY = lerp(16, 33);
    const hipX  = lerp(40, 25);
    const hipY  = lerp(48, 61);
    const kneeX = lerp(45, 52);
    const kneeY = lerp(64, 64);
    const footX = 43;
    const footY = 80;
    const shldX = lerp(43, 46);
    const shldY = lerp(26, 41);
    const handX = lerp(56, 68);
    const handY = lerp(38, 41);

    el.figHead.setAttribute("cx", headX.toFixed(1));
    el.figHead.setAttribute("cy", headY.toFixed(1));
    el.figTorso.setAttribute("x1", shldX.toFixed(1));
    el.figTorso.setAttribute("y1", shldY.toFixed(1));
    el.figTorso.setAttribute("x2", hipX.toFixed(1));
    el.figTorso.setAttribute("y2", hipY.toFixed(1));
    el.figArm.setAttribute("x1", shldX.toFixed(1));
    el.figArm.setAttribute("y1", (shldY + 2).toFixed(1));
    el.figArm.setAttribute("x2", handX.toFixed(1));
    el.figArm.setAttribute("y2", handY.toFixed(1));
    el.figThigh.setAttribute("x1", hipX.toFixed(1));
    el.figThigh.setAttribute("y1", hipY.toFixed(1));
    el.figThigh.setAttribute("x2", kneeX.toFixed(1));
    el.figThigh.setAttribute("y2", kneeY.toFixed(1));
    el.figShin.setAttribute("x1", kneeX.toFixed(1));
    el.figShin.setAttribute("y1", kneeY.toFixed(1));
    el.figShin.setAttribute("x2", footX.toFixed(1));
    el.figShin.setAttribute("y2", footY.toFixed(1));
    el.figFoot.setAttribute("x1", "41");
    el.figFoot.setAttribute("y1", "80");
    el.figFoot.setAttribute("x2", "51");
    el.figFoot.setAttribute("y2", "80");
  }

  // Calf raise pose: lift 0 = heels flat, 1 = high tiptoe
  function renderCalfFigure(lift) {
    const t = Math.max(0, Math.min(1, lift));
    const dy = -8.5 * t; // whole body rises cleanly onto toes

    const headY = 17 + dy;
    const shldY = 27 + dy;
    const hipY  = 48 + dy;
    const kneeY = 64 + dy;
    const ankleY = 80 + dy * 0.85;

    el.figHead.setAttribute("cx", "42");
    el.figHead.setAttribute("cy", headY.toFixed(1));
    el.figTorso.setAttribute("x1", "42");
    el.figTorso.setAttribute("y1", shldY.toFixed(1));
    el.figTorso.setAttribute("x2", "42");
    el.figTorso.setAttribute("y2", hipY.toFixed(1));
    // Arm gently touching imaginary wall/chair ahead for balance
    el.figArm.setAttribute("x1", "42");
    el.figArm.setAttribute("y1", (shldY + 2).toFixed(1));
    el.figArm.setAttribute("x2", "59");
    el.figArm.setAttribute("y2", (shldY + 5).toFixed(1));
    el.figThigh.setAttribute("x1", "42");
    el.figThigh.setAttribute("y1", hipY.toFixed(1));
    el.figThigh.setAttribute("x2", "43");
    el.figThigh.setAttribute("y2", kneeY.toFixed(1));
    el.figShin.setAttribute("x1", "43");
    el.figShin.setAttribute("y1", kneeY.toFixed(1));
    el.figShin.setAttribute("x2", "43");
    el.figShin.setAttribute("y2", ankleY.toFixed(1));
    // Heel lifts while toe stays planted on ground (y=80)
    el.figFoot.setAttribute("x1", "41");
    el.figFoot.setAttribute("y1", ankleY.toFixed(1));
    el.figFoot.setAttribute("x2", "51");
    el.figFoot.setAttribute("y2", "80");
  }

  function renderIdlePose() {
    if (config.mode === "calf") {
      renderCalfFigure(0);
    } else {
      renderSquatFigure(0);
    }
  }

  /* -------------------- Phase State Machine -------------------- */
  function enterPhase(phase, durationSec) {
    state.phase = phase;
    state.phaseDurationMs = durationSec * 1000;
    state.phaseRemainingMs = durationSec * 1000;
    state.lastSpokenSec = null;

    el.stage.className = `glass-panel coaching-stage phase-${phase}`;
    el.restActions.hidden = (phase !== "rest");
    el.doneSummary.hidden = (phase !== "done");

    if (phase === "ready") {
      el.phaseBadge.textContent = "준비";
      if (config.mode === "calf") {
        el.breathCue.textContent = "벽이나 의자를 살짝 짚고 발을 어깨너비로 서세요";
        speak(`${state.currentSet}세트 준비하세요`, 1.08);
      } else {
        el.breathCue.textContent = "어깨너비로 서고 코어에 가볍게 힘을 주세요";
        speak(`${state.currentSet}세트 준비하세요`, 1.08);
      }
      SFX.tick();
      renderIdlePose();
    } else if (phase === "down") {
      if (config.mode === "pulse") {
        el.phaseBadge.textContent = "90° 앉기 · 들이마시기";
        el.breathCue.textContent = "무릎이 90° 될 때까지 천천히 앉으세요";
        SFX.down();
        speak("90도로 천천히 앉으세요", 1.12);
      } else if (config.mode === "calf") {
        el.phaseBadge.textContent = "천천히 내리기 · 들이마시기";
        el.breathCue.textContent = "뒤꿈치를 쿵 떨어뜨리지 말고 3초간 천천히 내리세요";
        SFX.down();
        if (state.currentRep === 0) {
          speak("천천히 내리세요", 1.15);
        }
      } else {
        el.phaseBadge.textContent = "내려가기 · 들이마시기";
        el.breathCue.textContent = "코로 천천히 숨을 들이마시며 얕게 앉으세요";
        SFX.down();
        speak(state.currentRep === 0 ? "들이마시며 천천히 내려가세요" : "들이마시고", 1.15);
      }
    } else if (phase === "pulse-up") {
      const nextCount = state.currentRep + 1;
      const countWord = KOREAN_COUNTS[nextCount] || `${nextCount}`;
      el.phaseBadge.textContent = `▲ 2cm 올리고 버티기 (${nextCount}/${config.reps})`;
      el.breathCue.textContent = "약 2cm만 살짝 올린 채 '후—' 내쉬며 버티세요!";
      SFX.pulseUp();
      speak(nextCount === 1 ? "2센치 올리고 버티기, 하나" : `올리고, ${countWord}`, 1.18);
      renderSquatFigure(0.82);
    } else if (phase === "pulse-down") {
      const nextCount = state.currentRep + 1;
      el.phaseBadge.textContent = `▼ 2cm 내리고 버티기 (${nextCount}/${config.reps})`;
      el.breathCue.textContent = "다시 2cm 앉은(90°) 상태로 숨 고르며 버티세요";
      SFX.pulseDown();
      speak(nextCount === 1 ? "다시 2센치 내리고 버티기" : "내리고 버티기", 1.2);
      renderSquatFigure(1.0);
    } else if (phase === "hold") {
      if (config.mode === "calf") {
        el.phaseBadge.textContent = "최상단 수축 · 정지";
        el.breathCue.textContent = "까치발 최고점에서 종아리에 힘주고 잠시 고정";
        SFX.hold();
        renderCalfFigure(1);
      } else {
        el.phaseBadge.textContent = "하단 정지 · 무릎 정렬";
        el.breathCue.textContent = "흔들림 없이 잠시 고정 (숨 참지 마세요)";
        SFX.hold();
        renderSquatFigure(0.85);
      }
    } else if (phase === "up") {
      const nextCount = state.currentRep + 1;
      const countWord = KOREAN_COUNTS[nextCount] || `${nextCount}`;
      if (config.mode === "calf") {
        el.phaseBadge.textContent = `까치발 올리기 · 후— 내쉬기`;
        el.breathCue.textContent = "입으로 '후—' 내쉬며 뒤꿈치를 끝까지 들어 올리세요";
        SFX.up();
        speak(nextCount === 1 ? `후, 올리고 하나` : `후, ${countWord}`, 1.18);
      } else {
        el.phaseBadge.textContent = "올라오기 · 후— 내쉬기";
        el.breathCue.textContent = "입으로 '후—' 내쉬며 올라오세요! (숨 참기 금지)";
        SFX.up();
        speak(`후, ${countWord}`, 1.15);
      }
    } else if (phase === "rest") {
      el.phaseBadge.textContent = `${state.currentSet}세트 완료 · 휴식`;
      if (config.mode === "calf") {
        el.breathCue.textContent = "발목을 가볍게 돌리며 종아리 피로를 풀어주세요";
        speak(`${state.currentSet}세트 완료! ${config.restSec}초 휴식합니다.`, 1.06);
      } else if (config.mode === "pulse") {
        el.breathCue.textContent = "일어나세요! 다리를 가볍게 털며 호흡을 고르세요";
        speak(`일어나세요! ${state.currentSet}세트 완료, ${config.restSec}초 휴식합니다.`, 1.06);
      } else {
        el.breathCue.textContent = "호흡을 고르고 다리를 가볍게 풀어주세요";
        speak(`${state.currentSet}세트 완료! ${config.restSec}초 휴식합니다.`, 1.06);
      }
      SFX.setComplete();
      renderIdlePose();
    } else if (phase === "done") {
      state.status = "done";
      const exLabel = config.mode === "calf" ? "카프 레이즈" : "스쿼트";
      el.phaseBadge.textContent = "전체 완료 🎉";
      el.phaseTimer.textContent = "DONE";
      el.breathCue.textContent = `오늘 ${exLabel} 루틴을 완주하셨습니다!`;
      el.ringFill.style.strokeDashoffset = "0";
      el.doneSets.textContent = `${config.sets}세트`;
      el.doneReps.textContent = `${config.sets * config.reps}회`;
      el.doneElapsed.textContent = formatTime(state.totalElapsedMs);
      if (el.doneTip) {
        el.doneTip.textContent = config.mode === "calf"
          ? "💧 수고하셨습니다! 벽에 손을 대고 종아리를 15초씩 가볍게 늘려주시면 더욱 좋습니다."
          : "💧 수고하셨습니다! 운동 후 미온수 한 컵과 가벼운 햄스트링·종아리 스트레칭을 권장합니다.";
      }
      SFX.allDone();
      speak(`${exLabel} 전체 세트를 완료했습니다. 수고하셨습니다!`, 1.03);
      renderIdlePose();
      releaseWakeLock();
      updateControlsUI();
      saveCompletedExercise();
    }

    updateMetricsUI();
  }

  function advancePhase() {
    if (config.mode === "pulse") {
      if (state.phase === "ready") {
        enterPhase("down", config.downSec);
      } else if (state.phase === "down") {
        enterPhase("pulse-up", Math.max(1, config.holdSec));
      } else if (state.phase === "pulse-up") {
        enterPhase("pulse-down", Math.max(1, config.upSec));
      } else if (state.phase === "pulse-down") {
        state.currentRep += 1;
        if (state.currentRep >= config.reps) {
          if (state.currentSet >= config.sets) {
            enterPhase("done", 0);
          } else {
            enterPhase("rest", config.restSec);
          }
        } else {
          enterPhase("pulse-up", Math.max(1, config.holdSec));
        }
      } else if (state.phase === "rest") {
        state.currentSet += 1;
        state.currentRep = 0;
        enterPhase("ready", 3);
      }
      return;
    }

    if (config.mode === "calf") {
      // Calf Raise: ready -> up (올림) -> hold (최상단 정지) -> down (천천히 내림) -> rep++ -> rest / done
      if (state.phase === "ready") {
        enterPhase("up", config.upSec);
      } else if (state.phase === "up") {
        if (config.holdSec > 0) {
          enterPhase("hold", config.holdSec);
        } else {
          enterPhase("down", config.downSec);
        }
      } else if (state.phase === "hold") {
        enterPhase("down", config.downSec);
      } else if (state.phase === "down") {
        state.currentRep += 1;
        if (state.currentRep >= config.reps) {
          if (state.currentSet >= config.sets) {
            enterPhase("done", 0);
          } else {
            enterPhase("rest", config.restSec);
          }
        } else {
          enterPhase("up", config.upSec);
        }
      } else if (state.phase === "rest") {
        state.currentSet += 1;
        state.currentRep = 0;
        enterPhase("ready", 3);
      }
      return;
    }

    // Standard squat mode
    if (state.phase === "ready") {
      enterPhase("down", config.downSec);
    } else if (state.phase === "down") {
      if (config.holdSec > 0) {
        enterPhase("hold", config.holdSec);
      } else {
        enterPhase("up", config.upSec);
      }
    } else if (state.phase === "hold") {
      enterPhase("up", config.upSec);
    } else if (state.phase === "up") {
      state.currentRep += 1;
      if (state.currentRep >= config.reps) {
        if (state.currentSet >= config.sets) {
          enterPhase("done", 0);
        } else {
          enterPhase("rest", config.restSec);
        }
      } else {
        enterPhase("down", config.downSec);
      }
    } else if (state.phase === "rest") {
      state.currentSet += 1;
      state.currentRep = 0;
      enterPhase("ready", 3);
    }
  }

  /* -------------------- Animation Loop -------------------- */
  function loop(ts) {
    if (state.status !== "running") return;

    if (state.lastTickTs === null) {
      state.lastTickTs = ts;
    }
    const dt = ts - state.lastTickTs;
    state.lastTickTs = ts;

    state.totalElapsedMs += dt;
    state.phaseRemainingMs -= dt;

    if (state.phaseRemainingMs <= 0) {
      advancePhase();
      if (state.status !== "running") return;
    }

    renderFrame();
    rafId = requestAnimationFrame(loop);
  }

  function renderFrame() {
    const dur = Math.max(1, state.phaseDurationMs);
    const rem = Math.max(0, state.phaseRemainingMs);
    const progress = 1 - rem / dur; // 0 -> 1

    const offset = RING_CIRCUMFERENCE * (1 - progress);
    el.ringFill.style.strokeDashoffset = offset.toFixed(2);

    const secCeil = Math.ceil(rem / 1000);
    if (state.phase === "rest") {
      el.phaseTimer.textContent = formatTime(rem);
      if (secCeil <= 3 && secCeil >= 1 && state.lastSpokenSec !== secCeil) {
        state.lastSpokenSec = secCeil;
        SFX.tick();
        speak(`${secCeil}`, 1.2);
      }
    } else if (state.phase === "ready") {
      el.phaseTimer.textContent = String(secCeil);
      if (secCeil <= 2 && secCeil >= 1 && state.lastSpokenSec !== secCeil) {
        state.lastSpokenSec = secCeil;
        SFX.tick();
      }
    } else {
      el.phaseTimer.textContent = `${(rem / 1000).toFixed(1)}s`;
    }

    // Exercise figure animation
    if (config.mode === "calf") {
      if (state.phase === "up") {
        renderCalfFigure(progress);
      } else if (state.phase === "hold") {
        renderCalfFigure(1);
      } else if (state.phase === "down") {
        renderCalfFigure(1 - progress);
      }
    } else {
      if (state.phase === "down") {
        renderSquatFigure(config.mode === "pulse" ? progress : progress * 0.85);
      } else if (state.phase === "pulse-up") {
        const rise = Math.min(1, progress / 0.2);
        renderSquatFigure(1.0 - 0.18 * rise);
      } else if (state.phase === "pulse-down") {
        const drop = Math.min(1, progress / 0.2);
        renderSquatFigure(0.82 + 0.18 * drop);
      } else if (state.phase === "hold") {
        renderSquatFigure(0.85);
      } else if (state.phase === "up") {
        renderSquatFigure((1 - progress) * 0.85);
      }
    }

    el.elapsedLabel.textContent = formatTime(state.totalElapsedMs);
    updateOverallProgress();
  }

  /* -------------------- UI Updaters -------------------- */
  function formatTime(ms) {
    const totalSec = Math.max(0, Math.floor(ms / 1000));
    const m = Math.floor(totalSec / 60);
    const s = totalSec % 60;
    return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }

  function updateOverallProgress() {
    const totalReps = config.sets * config.reps;
    const completedReps = (state.currentSet - 1) * config.reps + state.currentRep;
    const pct = state.phase === "done"
      ? 100
      : Math.min(100, Math.round((completedReps / Math.max(1, totalReps)) * 100));
    el.progressLabel.textContent = `전체 진행률 ${pct}% (${completedReps}/${totalReps}회)`;
    el.progressBar.style.width = `${pct}%`;
  }

  function updateMetricsUI() {
    el.displaySet.textContent = String(state.currentSet);
    el.displayTotalSets.textContent = String(config.sets);
    el.displayRep.textContent = String(state.currentRep);
    el.displayTotalReps.textContent = String(config.reps);

    el.setDots.innerHTML = "";
    for (let i = 1; i <= config.sets; i++) {
      const dot = document.createElement("span");
      dot.className = "set-dot";
      if (state.phase === "done" || i < state.currentSet || (i === state.currentSet && state.phase === "rest")) {
        dot.classList.add("completed");
      } else if (i === state.currentSet && state.status !== "idle") {
        dot.classList.add("active");
      }
      el.setDots.appendChild(dot);
    }

    updateOverallProgress();
  }

  function updateControlsUI() {
    if (state.status === "running") {
      el.btnStartPause.textContent = "⏸ 일시정지";
      el.btnStartPause.classList.add("is-running");
    } else if (state.status === "paused") {
      el.btnStartPause.textContent = "▶ 계속하기";
      el.btnStartPause.classList.remove("is-running");
    } else if (state.status === "done") {
      el.btnStartPause.textContent = "↺ 다시 시작";
      el.btnStartPause.classList.remove("is-running");
    } else {
      el.btnStartPause.textContent = "▶ 시작하기";
      el.btnStartPause.classList.remove("is-running");
    }
  }

  function getIdleCueText() {
    if (config.mode === "pulse") {
      return `90° 앉기 ➔ 2cm 올림 ${config.holdSec}초 ➔ 2cm 내림 ${config.upSec}초 (×${config.reps}회)`;
    }
    if (config.mode === "calf") {
      return `까치발 올림 ${config.upSec}초 ➔ 최상단 ${config.holdSec}초 ➔ 천천히 내림 ${config.downSec}초`;
    }
    return "시작 버튼을 누르면 호흡 리듬에 맞춰 안내합니다";
  }

  function updateSettingsUI() {
    const isCalf = config.exercise === "calf";

    // Sync exercise tabs & panels
    document.querySelectorAll(".exercise-tab").forEach((tab) => {
      const active = tab.dataset.exercise === config.exercise;
      tab.classList.toggle("active", active);
      tab.setAttribute("aria-selected", String(active));
    });
    el.presetsSquat.hidden = isCalf;
    el.presetsCalf.hidden = !isCalf;
    el.safetySquat.hidden = isCalf;
    el.safetyCalf.hidden = !isCalf;

    el.headerTitle.textContent = isCalf ? "🦶 카프 레이즈" : "🏋️ 스쿼트 가이드";
    el.settingsTitle.textContent = isCalf ? "⚙️ 카프 레이즈 템포 설정" : "⚙️ 스쿼트 방식 & 템포 설정";

    document.getElementById("val-sets").textContent = String(config.sets);
    document.getElementById("val-reps").textContent = String(config.reps);
    document.getElementById("val-downSec").textContent = String(config.downSec);
    document.getElementById("val-holdSec").textContent = String(config.holdSec);
    document.getElementById("val-upSec").textContent = String(config.upSec);
    document.getElementById("val-restSec").textContent = String(config.restSec);

    if (config.mode === "pulse") {
      el.modeChip.textContent = `🔥 90° 2cm 펄스 홀드 (${config.reps}회 × ${config.sets}세트)`;
      el.lblReps.textContent = "세트당 펄스 반복(회)";
      el.lblDownSec.textContent = "90° 앉기 준비(초)";
      el.lblHoldSec.textContent = "2cm 올림 버티기(초)";
      el.lblUpSec.textContent = "2cm 내림 버티기(초)";
      el.settingsSummary.textContent =
        `${config.sets}세트 × ${config.reps}회 · 90° 앉기 ${config.downSec}초 / 2cm 올림 ${config.holdSec}초 / 2cm 내림 ${config.upSec}초 · 휴식 ${config.restSec}초`;
    } else if (config.mode === "calf") {
      el.modeChip.textContent = `🦶 카프 레이즈 (${config.reps}회 × ${config.sets}세트)`;
      el.lblReps.textContent = "세트당 횟수";
      el.lblDownSec.textContent = "천천히 내리기(초)";
      el.lblHoldSec.textContent = "최상단 정지(초)";
      el.lblUpSec.textContent = "까치발 올리기(초)";
      el.settingsSummary.textContent =
        `${config.sets}세트 × ${config.reps}회 · 올림 ${config.upSec}초 / 정지 ${config.holdSec}초 / 내림 ${config.downSec}초 · 휴식 ${config.restSec}초`;
    } else {
      el.modeChip.textContent = `🌿 일반 템포 스쿼트 (${config.reps}회 × ${config.sets}세트)`;
      el.lblReps.textContent = "세트당 횟수";
      el.lblDownSec.textContent = "내림 · 들이마시기(초)";
      el.lblHoldSec.textContent = "하단 정지(초)";
      el.lblUpSec.textContent = "올림 · 내쉬기(초)";
      el.settingsSummary.textContent =
        `${config.sets}세트 × ${config.reps}회 · 내림 ${config.downSec}초 / 정지 ${config.holdSec}초 / 올림 ${config.upSec}초 · 휴식 ${config.restSec}초`;
    }

    document.querySelectorAll(".preset-btn").forEach((btn) => {
      const p = PRESETS[btn.dataset.preset];
      const match = p && Object.keys(p).every((k) => p[k] === config[k]);
      btn.classList.toggle("active", Boolean(match));
    });

    if (state.status === "idle") {
      el.breathCue.textContent = getIdleCueText();
      renderIdlePose();
      updateMetricsUI();
    }
  }

  /* -------------------- Actions -------------------- */
  function switchExercise(exerciseKey) {
    if (config.exercise === exerciseKey) return;
    resetSession(true);
    config = { ...savedStore[exerciseKey] };
    saveConfig();
    updateSettingsUI();
    resetSession(false);
  }

  function startOrPause() {
    ensureAudioContext();

    if (state.status === "idle" || state.status === "done") {
      resetSession(false);
      state.status = "running";
      state.lastTickTs = null;
      requestWakeLock();
      enterPhase("ready", 3);
      updateControlsUI();
      rafId = requestAnimationFrame(loop);
    } else if (state.status === "running") {
      state.status = "paused";
      if (rafId) cancelAnimationFrame(rafId);
      if ("speechSynthesis" in window) window.speechSynthesis.cancel();
      releaseWakeLock();
      el.phaseBadge.textContent = "일시정지";
      updateControlsUI();
    } else if (state.status === "paused") {
      state.status = "running";
      state.lastTickTs = null;
      requestWakeLock();
      updateControlsUI();
      rafId = requestAnimationFrame(loop);
    }
  }

  function resetSession(cancelSpeech = true) {
    if (rafId) cancelAnimationFrame(rafId);
    if (cancelSpeech && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    releaseWakeLock();

    state = {
      status: "idle",
      phase: "idle",
      currentSet: 1,
      currentRep: 0,
      phaseDurationMs: 0,
      phaseRemainingMs: 0,
      lastTickTs: null,
      lastSpokenSec: null,
      totalElapsedMs: 0,
    };

    el.stage.className = "glass-panel coaching-stage phase-idle";
    el.phaseBadge.textContent = "대기 중";
    el.phaseTimer.textContent = "READY";
    el.breathCue.textContent = getIdleCueText();
    el.ringFill.style.strokeDashoffset = String(RING_CIRCUMFERENCE);
    el.restActions.hidden = true;
    el.doneSummary.hidden = true;
    el.elapsedLabel.textContent = "00:00";

    renderIdlePose();
    updateMetricsUI();
    updateControlsUI();
  }

  /* -------------------- Server Record Sync -------------------- */
  async function saveCompletedExercise() {
    lastSavedLogId = null;
    if (el.doneSaveStatus) el.doneSaveStatus.textContent = "💾 운동기록 저장 중...";
    if (el.btnUndoSave) el.btnUndoSave.hidden = true;
    try {
      const res = await fetch("/api/squat/complete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        cache: "no-store",
        body: JSON.stringify({
          mode: config.mode,
          sets: config.sets,
          reps: config.reps,
          total_reps: config.sets * config.reps,
          duration_seconds: Math.max(1, Math.round(state.totalElapsedMs / 1000)),
        }),
      });
      const data = await res.json();
      if (data.status === "success") {
        lastSavedLogId = data.id;
        if (el.doneSaveStatus) {
          el.doneSaveStatus.textContent = `✅ ${data.log_date} 운동기록에 자동 저장됨`;
        }
        if (el.btnUndoSave) el.btnUndoSave.hidden = false;
      } else if (el.doneSaveStatus) {
        el.doneSaveStatus.textContent = "⚠️ 기록 저장 실패";
      }
    } catch (_) {
      if (el.doneSaveStatus) el.doneSaveStatus.textContent = "⚠️ 서버 연결 오류로 저장 실패";
    }
  }

  async function undoSavedExercise() {
    if (!lastSavedLogId) return;
    const targetId = lastSavedLogId;
    try {
      const res = await fetch(`/api/squat/${targetId}`, {
        method: "DELETE",
        cache: "no-store",
      });
      const data = await res.json();
      if (data.status === "success") {
        lastSavedLogId = null;
        if (el.doneSaveStatus) el.doneSaveStatus.textContent = "🗑️ 방금 저장된 운동 기록을 취소했습니다";
        if (el.btnUndoSave) el.btnUndoSave.hidden = true;
      }
    } catch (_) { /* ignore */ }
  }

  /* -------------------- Event Bindings -------------------- */
  el.btnStartPause.addEventListener("click", startOrPause);
  el.btnReset.addEventListener("click", () => resetSession(true));
  if (el.btnUndoSave) el.btnUndoSave.addEventListener("click", undoSavedExercise);

  document.querySelectorAll(".exercise-tab").forEach((tab) => {
    tab.addEventListener("click", () => switchExercise(tab.dataset.exercise));
  });

  el.btnRestPlus15.addEventListener("click", () => {
    if (state.phase === "rest") {
      state.phaseDurationMs += 15000;
      state.phaseRemainingMs += 15000;
      SFX.tick();
    }
  });

  el.btnRestSkip.addEventListener("click", () => {
    if (state.phase === "rest") {
      state.phaseRemainingMs = 0;
      if (state.status === "paused") {
        startOrPause();
      }
    }
  });

  el.btnToggleVoice.addEventListener("click", () => {
    audioPrefs.voice = !audioPrefs.voice;
    el.btnToggleVoice.classList.toggle("active", audioPrefs.voice);
    el.btnToggleVoice.setAttribute("aria-pressed", String(audioPrefs.voice));
    if (!audioPrefs.voice && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  });

  el.btnToggleBeep.addEventListener("click", () => {
    audioPrefs.beep = !audioPrefs.beep;
    el.btnToggleBeep.classList.toggle("active", audioPrefs.beep);
    el.btnToggleBeep.setAttribute("aria-pressed", String(audioPrefs.beep));
    if (audioPrefs.beep) SFX.tick();
  });

  el.btnToggleSettings.addEventListener("click", () => {
    const isHidden = el.steppersPanel.hidden;
    el.steppersPanel.hidden = !isHidden;
    el.btnToggleSettings.setAttribute("aria-expanded", String(isHidden));
    el.btnToggleSettings.textContent = isHidden ? "세부 조정 ▴" : "세부 조정 ▾";
  });

  document.querySelectorAll(".preset-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const preset = PRESETS[btn.dataset.preset];
      if (!preset) return;
      config = { ...preset };
      saveConfig();
      updateSettingsUI();
      if (state.status === "idle" || state.status === "done") {
        resetSession(false);
      }
    });
  });

  document.querySelectorAll(".step-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const field = btn.dataset.field;
      const delta = Number(btn.dataset.delta);
      const lim = LIMITS[field];
      if (!lim) return;
      const minVal = (config.mode === "pulse" && field === "holdSec") ? 1 : lim.min;
      const nextVal = Math.max(minVal, Math.min(lim.max, config[field] + delta));
      if (nextVal !== config[field]) {
        config[field] = nextVal;
        saveConfig();
        updateSettingsUI();
      }
    });
  });

  document.addEventListener("keydown", (e) => {
    if (e.target.tagName === "BUTTON" || e.target.tagName === "INPUT") return;
    if (e.code === "Space") {
      e.preventDefault();
      startOrPause();
    } else if (e.key === "r" || e.key === "R") {
      resetSession(true);
    }
  });

  // Initial render
  updateSettingsUI();
  resetSession(false);
})();
