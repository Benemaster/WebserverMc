document.querySelectorAll(".sort-field select").forEach((select) => {
  select.addEventListener("change", () => select.form.requestSubmit());
});

const countdown = document.querySelector("[data-countdown]");
const countdownWrap = document.querySelector(".countdown-wrap");
const timelineHoverArea = document.querySelector(".hub-hero") || countdownWrap;

if (countdown) {
  const targetTime = Date.parse(countdown.dataset.target);
  const countdownInner = countdownWrap
    ? countdownWrap.querySelector(".countdown-inner")
    : null;
  const daysElement = countdown.querySelector("[data-days]");
  const hoursElement = countdown.querySelector("[data-hours]");
  const minutesElement = countdown.querySelector("[data-minutes]");
  const secondsElement = countdown.querySelector("[data-seconds]");

  function updateCountdown() {
    const now = Date.now();
    const remaining = Math.max(0, targetTime - now);
    const hasStarted = Number.isFinite(targetTime) && now >= targetTime;
    const totalSeconds = Math.floor(remaining / 1000);
    const days = Math.floor(totalSeconds / 86400);
    const hours = Math.floor((totalSeconds % 86400) / 3600);
    const minutes = Math.floor((totalSeconds % 3600) / 60);
    const seconds = totalSeconds % 60;

    daysElement.textContent = String(days).padStart(3, "0");
    hoursElement.textContent = String(hours).padStart(2, "0");
    minutesElement.textContent = String(minutes).padStart(2, "0");
    secondsElement.textContent = String(seconds).padStart(2, "0");

    if (countdownWrap && countdownInner) {
      countdownWrap.dataset.serverStarted = String(hasStarted);
      countdownInner.setAttribute("aria-hidden", String(hasStarted));
      countdownInner.inert = hasStarted;
    }

    if (hasStarted) {
      countdown.setAttribute("data-finished", "");
      countdown.setAttribute("aria-label", "Der Serverstart ist erreicht.");
    }
  }

  updateCountdown();
  window.setInterval(updateCountdown, 1000);
}

const timeline = document.querySelector("[data-timeline]");
const timelineToggle = document.querySelector("[data-timeline-toggle]");

if (countdownWrap && timeline && timelineToggle) {
  const milestones = Array.from(timeline.querySelectorAll("[data-milestone]"))
    .map((element) => ({
      element,
      time: Date.parse(element.dataset.date),
      dateLabel: element.querySelector("[data-milestone-date]"),
    }))
    .filter((milestone) => Number.isFinite(milestone.time));
  let isHovered = false;
  let isFocused = false;
  let isPinned = false;
  let animationFrame = null;
  let hoverCloseTimeout = null;

  function clearHoverCloseTimeout() {
    if (hoverCloseTimeout !== null) {
      window.clearTimeout(hoverCloseTimeout);
      hoverCloseTimeout = null;
    }
  }

  function setTimelineOpen() {
    const serverStarted = countdownWrap.dataset.serverStarted === "true";
    const timelineExpired = countdownWrap.dataset.timelineExpired === "true";
    const isOpen = !timelineExpired &&
      (serverStarted || isHovered || isFocused || isPinned);
    const wasOpen = timeline.dataset.open === "true";
    timeline.setAttribute("aria-hidden", String(!isOpen));
    timeline.inert = !isOpen;
    timelineToggle.setAttribute("aria-expanded", String(isOpen));
    if (wasOpen === isOpen) return;

    if (animationFrame !== null) {
      window.cancelAnimationFrame(animationFrame);
      animationFrame = null;
    }

    if (
      window.matchMedia &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ) {
      timeline.dataset.open = String(isOpen);
      timeline.style.height = isOpen ? "auto" : "0px";
      return;
    }

    const currentHeight = timeline.getBoundingClientRect().height;
    if (isOpen) {
      timeline.dataset.open = "true";
      timeline.style.height = "auto";
      const expandedHeight = timeline.getBoundingClientRect().height;
      timeline.style.height = `${currentHeight}px`;
      void timeline.offsetHeight;
      animationFrame = window.requestAnimationFrame(() => {
        if (timeline.dataset.open === "true") {
          timeline.style.height = `${expandedHeight}px`;
        }
      });
    } else {
      timeline.style.height = `${currentHeight}px`;
      void timeline.offsetHeight;
      timeline.dataset.open = "false";
      animationFrame = window.requestAnimationFrame(() => {
        if (timeline.dataset.open === "false") {
          timeline.style.height = "0px";
        }
      });
    }
  }

  timeline.addEventListener("transitionend", (event) => {
    if (
      event.target === timeline &&
      event.propertyName === "height" &&
      timeline.dataset.open === "true"
    ) {
      timeline.style.height = "auto";
    }
  });

  function updateTimeline() {
    if (milestones.length === 0) return;

    const now = Date.now();
    const segmentCount = milestones.length - 1;
    const timelineExpired = now >= milestones[milestones.length - 1].time;
    const serverStartTime = countdown ? Date.parse(countdown.dataset.target) : Infinity;
    countdownWrap.dataset.serverStarted = String(now >= serverStartTime);
    const nextIndex = milestones.findIndex((milestone) => milestone.time > now);
    let progress = 0;

    if (segmentCount > 0) {
      if (nextIndex === -1) {
        progress = 100;
      } else if (nextIndex > 0) {
        const previousMilestone = milestones[nextIndex - 1];
        const nextMilestone = milestones[nextIndex];
        const duration = nextMilestone.time - previousMilestone.time;
        const segmentProgress = duration > 0
          ? Math.min(1, Math.max(0, (now - previousMilestone.time) / duration))
          : 0;
        progress = ((nextIndex - 1 + segmentProgress) / segmentCount) * 100;
      }
    }

    timeline.style.setProperty("--timeline-progress", `${progress}%`);

    milestones.forEach((milestone, index) => {
      const position = segmentCount > 0 ? (index / segmentCount) * 100 : 0;
      milestone.element.style.setProperty("--milestone-position", `${position}%`);
      milestone.element.dataset.state =
        nextIndex === -1 ? "complete" : index < nextIndex ? "complete" : index === nextIndex ? "active" : "upcoming";

      if (milestone.dateLabel) {
        milestone.dateLabel.dateTime = new Date(milestone.time).toISOString();
      }
    });

    if (timelineExpired && countdownWrap.dataset.timelineExpired !== "true") {
      const currentHeight = countdownWrap.getBoundingClientRect().height;
      countdownWrap.style.height = `${currentHeight}px`;
      void countdownWrap.offsetHeight;
      countdownWrap.dataset.timelineExpired = "true";
      countdownWrap.setAttribute("aria-hidden", "true");
      clearHoverCloseTimeout();
      isHovered = false;
      isFocused = false;
      isPinned = false;
      setTimelineOpen();

      if (
        window.matchMedia &&
        window.matchMedia("(prefers-reduced-motion: reduce)").matches
      ) {
        countdownWrap.style.height = "0px";
      } else {
        window.requestAnimationFrame(() => {
          if (countdownWrap.dataset.timelineExpired === "true") {
            countdownWrap.style.height = "0px";
          }
        });
      }
      return;
    }

    countdownWrap.dataset.timelineExpired = String(timelineExpired);
    countdownWrap.setAttribute("aria-hidden", String(timelineExpired));
    setTimelineOpen();
  }

  countdownWrap.addEventListener("pointerenter", () => {
    clearHoverCloseTimeout();
    isHovered = true;
    setTimelineOpen();
  });
  timelineHoverArea.addEventListener("pointerenter", () => {
    if (timeline.dataset.open === "true") {
      clearHoverCloseTimeout();
    }
  });
  timelineHoverArea.addEventListener("pointerleave", () => {
    clearHoverCloseTimeout();
    hoverCloseTimeout = window.setTimeout(() => {
      hoverCloseTimeout = null;
      isHovered = false;
      setTimelineOpen();
    }, 500);
  });
  countdownWrap.addEventListener("focusin", () => {
    isFocused = true;
    setTimelineOpen();
  });
  countdownWrap.addEventListener("focusout", (event) => {
    if (!countdownWrap.contains(event.relatedTarget)) {
      isFocused = false;
      setTimelineOpen();
    }
  });
  timelineToggle.addEventListener("click", () => {
    isPinned = !isPinned;
    setTimelineOpen();
  });

  updateTimeline();
  window.setInterval(updateTimeline, 1000);
}
