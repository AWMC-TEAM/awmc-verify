/**
 * AWMC-Verify — 零依赖原生 Web Component (<awmc-verify>)
 *
 * 用法示例：
 *   <script src="/static/awmc-verify.js"></script>
 *   <awmc-verify
 *     api-base=""
 *     types="maimai,wire"
 *     difficulty="medium"
 *     theme="light">
 *   </awmc-verify>
 *
 * 事件（bubbles: true, composed: true）：
 *   - verified : { passToken, token, kind, type, elapsedMs, expiresAt }
 *   - failed   : { status, attemptsLeft, message, token, kind }
 *   - expired  : { token, kind, message }
 *   - loaded   : { token, kind, type, typeLabel, difficulty, inputMode, options, digits, ttlSeconds, maxAttempts }
 *
 * 实例方法：
 *   - el.refresh()      重新拉取一道题目
 *   - el.reset()        重置验证状态并重新拉取题目
 *   - el.getPassToken() 返回当前有效 pass_token（未通过时为 null）
 */
(function (globalScope) {
  "use strict";

  const TAG_NAME = "awmc-verify";
  const DEFAULT_FIELD_NAME = "awmc_verify_pass_token";

  const DIFFICULTY_LABELS = {
    easy: "简单",
    medium: "中等",
    hard: "困难",
    devil: "魔鬼",
  };

  const TYPE_SHORT_LABELS = {
    maimai: "蓝图角色",
    chara: "蓝图角色",
    wire: "有机细线",
    note: "音符滑条",
    motion: "动态噪点 GIF",
    mirror: "曲绘镜像",
  };

  const STYLES = `
    :host {
      display: block;
      width: 100%;
      max-width: 440px;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
      -webkit-font-smoothing: antialiased;
      box-sizing: border-box;

      /* Light theme (maimai airy blue-violet candy) */
      --av-bg: linear-gradient(160deg, #ffffff 0%, #f5f8ff 55%, #f7f4ff 100%);
      --av-surface: rgba(255, 255, 255, 0.9);
      --av-surface-2: #f1f5fe;
      --av-border: rgba(99, 132, 245, 0.22);
      --av-border-strong: rgba(99, 132, 245, 0.42);
      --av-shadow: 0 14px 36px -12px rgba(61, 90, 214, 0.2), 0 4px 12px -4px rgba(139, 92, 246, 0.12);
      --av-text: #1c2541;
      --av-text-muted: #5a6789;
      --av-accent: #4c7dff;
      --av-accent-2: #8b5cf6;
      --av-accent-grad: linear-gradient(135deg, #38bdf8 0%, #5b7cfa 52%, #a855f7 100%);
      --av-pill-bg: rgba(76, 125, 255, 0.11);
      --av-pill-text: #3458d6;
      --av-btn-bg: #ffffff;
      --av-btn-hover: linear-gradient(135deg, #4f86ff 0%, #8b5cf6 100%);
      --av-btn-border: rgba(99, 132, 245, 0.24);
      --av-btn-shadow: 0 2px 6px rgba(59, 91, 219, 0.08);
      --av-input-bg: #ffffff;
      --av-stage-bg: #ebf1fc;
      --av-highlight-bg: rgba(139, 92, 246, 0.13);
      --av-highlight-text: #6d28d9;
      --av-ok-bg: linear-gradient(145deg, #ecfdf5 0%, #f0fdfa 58%, #eef6ff 100%);
      --av-ok-border: rgba(16, 185, 129, 0.34);
      --av-ok-text: #047857;
      --av-ok-sub: #0f766e;
      --av-err-bg: rgba(244, 63, 94, 0.1);
      --av-err-border: rgba(244, 63, 94, 0.28);
      --av-err-text: #be123c;
      --av-warn-text: #b45309;
      --av-track: rgba(99, 132, 245, 0.13);
      --av-shimmer-a: #e8eefc;
      --av-shimmer-b: #f6f9ff;
    }

    :host([theme="dark"]) {
      --av-bg: linear-gradient(160deg, #12182b 0%, #151c33 58%, #1d1836 100%);
      --av-surface: rgba(24, 31, 56, 0.88);
      --av-surface-2: rgba(34, 43, 74, 0.9);
      --av-border: rgba(129, 161, 255, 0.22);
      --av-border-strong: rgba(139, 168, 255, 0.45);
      --av-shadow: 0 18px 42px -14px rgba(5, 8, 22, 0.72), 0 0 0 1px rgba(129, 140, 248, 0.12);
      --av-text: #f1f5ff;
      --av-text-muted: #9aa7c7;
      --av-accent: #60a5fa;
      --av-accent-2: #c084fc;
      --av-accent-grad: linear-gradient(135deg, #38bdf8 0%, #6366f1 52%, #c084fc 100%);
      --av-pill-bg: rgba(96, 165, 250, 0.16);
      --av-pill-text: #93c5fd;
      --av-btn-bg: rgba(30, 39, 68, 0.94);
      --av-btn-hover: linear-gradient(135deg, #38bdf8 0%, #818cf8 55%, #a855f7 100%);
      --av-btn-border: rgba(129, 161, 255, 0.24);
      --av-btn-shadow: 0 2px 8px rgba(0, 0, 0, 0.26);
      --av-input-bg: rgba(17, 23, 42, 0.92);
      --av-stage-bg: #0f1526;
      --av-highlight-bg: rgba(192, 132, 252, 0.2);
      --av-highlight-text: #e9d5ff;
      --av-ok-bg: linear-gradient(145deg, rgba(6, 78, 59, 0.46) 0%, rgba(17, 94, 89, 0.34) 55%, rgba(30, 58, 138, 0.32) 100%);
      --av-ok-border: rgba(52, 211, 153, 0.38);
      --av-ok-text: #6ee7b7;
      --av-ok-sub: #a7f3d0;
      --av-err-bg: rgba(244, 63, 94, 0.16);
      --av-err-border: rgba(251, 113, 133, 0.34);
      --av-err-text: #fda4af;
      --av-warn-text: #fcd34d;
      --av-track: rgba(148, 163, 184, 0.18);
      --av-shimmer-a: #1a2340;
      --av-shimmer-b: #253156;
    }

    *, *::before, *::after {
      box-sizing: border-box;
    }

    .card {
      position: relative;
      border-radius: 20px;
      background: var(--av-bg);
      border: 1px solid var(--av-border);
      box-shadow: var(--av-shadow);
      color: var(--av-text);
      overflow: hidden;
      transition: border-color 0.22s ease, box-shadow 0.22s ease, transform 0.22s ease;
    }

    .card.shake {
      animation: av-shake 0.38s cubic-bezier(0.36, 0.07, 0.19, 0.97) both;
    }

    @keyframes av-shake {
      10%, 90% { transform: translateX(-2px); }
      20%, 80% { transform: translateX(4px); }
      30%, 50%, 70% { transform: translateX(-5px); }
      40%, 60% { transform: translateX(5px); }
    }

    /* Top header */
    .header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      padding: 12px 14px 10px;
      background: var(--av-surface);
      border-bottom: 1px solid var(--av-border);
    }

    .header-left {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 6px;
      min-width: 0;
    }

    .brand {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 12px;
      font-weight: 800;
      letter-spacing: 0.02em;
      background: var(--av-accent-grad);
      -webkit-background-clip: text;
      background-clip: text;
      color: transparent;
      white-space: nowrap;
      margin-right: 2px;
    }

    .brand-dot {
      width: 10px;
      height: 10px;
      border-radius: 50%;
      background: var(--av-accent-grad);
      box-shadow: 0 0 0 3px var(--av-pill-bg);
      flex-shrink: 0;
    }

    .pill {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      padding: 3px 9px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 700;
      line-height: 1.3;
      white-space: nowrap;
      background: var(--av-pill-bg);
      color: var(--av-pill-text);
    }

    .pill.diff-easy {
      background: rgba(16, 185, 129, 0.14);
      color: #059669;
    }
    :host([theme="dark"]) .pill.diff-easy { color: #6ee7b7; }

    .pill.diff-medium {
      background: rgba(59, 130, 246, 0.14);
      color: #2563eb;
    }
    :host([theme="dark"]) .pill.diff-medium { color: #93c5fd; }

    .pill.diff-hard {
      background: rgba(245, 158, 11, 0.16);
      color: #d97706;
    }
    :host([theme="dark"]) .pill.diff-hard { color: #fcd34d; }

    .pill.diff-devil {
      background: rgba(236, 72, 153, 0.16);
      color: #db2777;
    }
    :host([theme="dark"]) .pill.diff-devil { color: #f9a8d4; }

    .header-right {
      display: flex;
      align-items: center;
      gap: 6px;
      flex-shrink: 0;
    }

    .timer-badge {
      font-variant-numeric: tabular-nums;
      font-size: 11px;
      font-weight: 700;
      color: var(--av-text-muted);
      padding: 3px 7px;
      border-radius: 8px;
      background: var(--av-surface-2);
      min-width: 38px;
      text-align: center;
    }

    .timer-badge.warn { color: var(--av-warn-text); }
    .timer-badge.danger { color: var(--av-err-text); }

    .icon-btn {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 30px;
      height: 30px;
      border-radius: 10px;
      border: 1px solid var(--av-border);
      background: var(--av-btn-bg);
      color: var(--av-text-muted);
      cursor: pointer;
      transition: all 0.18s ease;
      padding: 0;
    }

    .icon-btn:hover:not(:disabled) {
      color: var(--av-accent);
      border-color: var(--av-border-strong);
      transform: translateY(-1px);
    }

    .icon-btn:disabled {
      opacity: 0.5;
      cursor: not-allowed;
    }

    .icon-btn.spinning svg {
      animation: av-spin 0.75s linear infinite;
    }

    @keyframes av-spin {
      from { transform: rotate(0deg); }
      to { transform: rotate(360deg); }
    }

    /* Countdown progress bar */
    .progress-track {
      height: 3px;
      width: 100%;
      background: var(--av-track);
      overflow: hidden;
    }

    .progress-fill {
      height: 100%;
      width: 100%;
      background: var(--av-accent-grad);
      transform-origin: left center;
      transition: width 0.25s linear, background 0.3s ease;
    }

    .progress-fill.warn {
      background: linear-gradient(90deg, #f59e0b, #fb923c);
    }

    .progress-fill.danger {
      background: linear-gradient(90deg, #f43f5e, #ef4444);
    }

    /* Main content body */
    .body {
      padding: 14px;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }

    .stage {
      position: relative;
      width: 100%;
      min-height: 196px;
      border-radius: 14px;
      background: var(--av-stage-bg);
      border: 1px solid var(--av-border);
      overflow: hidden;
      display: flex;
      align-items: center;
      justify-content: center;
    }

    .stage img {
      display: block;
      width: 100%;
      height: auto;
      max-height: 340px;
      object-fit: contain;
      user-select: none;
      -webkit-user-drag: none;
      cursor: zoom-in;
      transition: opacity 0.22s ease, transform 0.2s ease;
    }

    .stage img.hidden {
      display: none;
    }

    .skeleton {
      position: absolute;
      inset: 0;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 10px;
      background: linear-gradient(
        105deg,
        var(--av-shimmer-a) 25%,
        var(--av-shimmer-b) 50%,
        var(--av-shimmer-a) 75%
      );
      background-size: 220% 100%;
      animation: av-shimmer 1.3s ease-in-out infinite;
      color: var(--av-text-muted);
      font-size: 12px;
      font-weight: 600;
    }

    .skeleton.hidden { display: none; }

    @keyframes av-shimmer {
      0% { background-position: 200% 0; }
      100% { background-position: -20% 0; }
    }

    .stage-overlay {
      position: absolute;
      inset: 0;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 10px;
      padding: 18px;
      text-align: center;
      background: rgba(15, 23, 42, 0.72);
      backdrop-filter: blur(6px);
      -webkit-backdrop-filter: blur(6px);
      color: #ffffff;
    }

    .stage-overlay.hidden { display: none; }

    .overlay-title {
      font-size: 14px;
      font-weight: 700;
      line-height: 1.4;
    }

    .overlay-btn {
      border: none;
      border-radius: 999px;
      padding: 8px 18px;
      font-size: 13px;
      font-weight: 700;
      color: #ffffff;
      background: var(--av-accent-grad);
      cursor: pointer;
      box-shadow: 0 6px 18px rgba(79, 70, 229, 0.35);
      transition: transform 0.16s ease, filter 0.16s ease;
    }

    .overlay-btn:hover {
      transform: translateY(-1px);
      filter: brightness(1.06);
    }

    .question-box {
      padding: 10px 12px;
      border-radius: 12px;
      background: var(--av-surface-2);
      border: 1px solid var(--av-border);
      font-size: 13px;
      line-height: 1.55;
      color: var(--av-text);
      font-weight: 500;
    }

    .q-highlight {
      display: inline-block;
      padding: 0 6px;
      margin: 0 2px;
      border-radius: 6px;
      background: var(--av-highlight-bg);
      color: var(--av-highlight-text);
      font-weight: 800;
    }

    .q-sub {
      margin-top: 4px;
      font-size: 11.5px;
      color: var(--av-text-muted);
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }

    /* Choice quick-click grid */
    .choice-wrap {
      display: flex;
      flex-direction: column;
      gap: 9px;
    }

    .choice-grid {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 8px;
    }

    .choice-grid.cols-3 { grid-template-columns: repeat(3, minmax(0, 1fr)); }
    .choice-grid.cols-4 { grid-template-columns: repeat(4, minmax(0, 1fr)); }
    .choice-grid.cols-5 { grid-template-columns: repeat(5, minmax(0, 1fr)); }
    .choice-grid.cols-7 { grid-template-columns: repeat(7, minmax(0, 1fr)); }

    @media (max-width: 400px) {
      .choice-grid.cols-7 { grid-template-columns: repeat(4, minmax(0, 1fr)); }
      .choice-grid.cols-5 { grid-template-columns: repeat(5, minmax(0, 1fr)); }
    }

    .choice-btn {
      position: relative;
      height: 40px;
      border-radius: 12px;
      border: 1px solid var(--av-btn-border);
      background: var(--av-btn-bg);
      color: var(--av-text);
      font-size: 15px;
      font-weight: 800;
      font-variant-numeric: tabular-nums;
      cursor: pointer;
      box-shadow: var(--av-btn-shadow);
      transition: transform 0.14s ease, background 0.16s ease, color 0.16s ease, border-color 0.16s ease, box-shadow 0.16s ease;
    }

    .choice-btn:hover:not(:disabled) {
      background: var(--av-btn-hover);
      color: #ffffff;
      border-color: transparent;
      transform: translateY(-2px);
      box-shadow: 0 8px 18px -6px rgba(91, 124, 250, 0.55);
    }

    .choice-btn:active:not(:disabled) {
      transform: translateY(0) scale(0.97);
    }

    .choice-btn:disabled {
      opacity: 0.55;
      cursor: not-allowed;
    }

    .choice-btn.selected {
      background: var(--av-accent-grad);
      color: #ffffff;
      border-color: transparent;
    }

    /* Compact manual fallback input in choice mode */
    .manual-row {
      display: flex;
      align-items: center;
      gap: 7px;
    }

    .manual-input {
      flex: 1;
      height: 34px;
      border-radius: 10px;
      border: 1px solid var(--av-border);
      background: var(--av-input-bg);
      color: var(--av-text);
      padding: 0 10px;
      font-size: 12.5px;
      outline: none;
      transition: border-color 0.16s ease, box-shadow 0.16s ease;
    }

    .manual-input:focus {
      border-color: var(--av-accent);
      box-shadow: 0 0 0 3px var(--av-pill-bg);
    }

    .manual-submit {
      height: 34px;
      padding: 0 13px;
      border-radius: 10px;
      border: 1px solid var(--av-border-strong);
      background: var(--av-surface-2);
      color: var(--av-pill-text);
      font-size: 12px;
      font-weight: 700;
      cursor: pointer;
      white-space: nowrap;
      transition: all 0.15s ease;
    }

    .manual-submit:hover:not(:disabled) {
      background: var(--av-accent-grad);
      color: #ffffff;
      border-color: transparent;
    }

    /* Motion digits input mode */
    .digits-wrap {
      display: flex;
      flex-direction: column;
      gap: 9px;
    }

    .digits-tip {
      font-size: 12px;
      font-weight: 600;
      color: var(--av-pill-text);
      display: flex;
      align-items: center;
      gap: 6px;
    }

    .digits-row {
      display: flex;
      gap: 8px;
      align-items: stretch;
    }

    .digits-input {
      flex: 1;
      min-width: 0;
      height: 46px;
      border-radius: 13px;
      border: 1.5px solid var(--av-border-strong);
      background: var(--av-input-bg);
      color: var(--av-text);
      text-align: center;
      font-size: 22px;
      font-weight: 800;
      letter-spacing: 0.28em;
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      padding: 0 12px;
      outline: none;
      transition: border-color 0.18s ease, box-shadow 0.18s ease;
    }

    .digits-input::placeholder {
      letter-spacing: 0.04em;
      font-size: 13px;
      font-weight: 500;
      color: var(--av-text-muted);
      font-family: inherit;
    }

    .digits-input:focus {
      border-color: var(--av-accent);
      box-shadow: 0 0 0 4px var(--av-pill-bg);
    }

    .primary-submit {
      height: 46px;
      padding: 0 18px;
      border: none;
      border-radius: 13px;
      background: var(--av-accent-grad);
      color: #ffffff;
      font-size: 14px;
      font-weight: 800;
      cursor: pointer;
      white-space: nowrap;
      box-shadow: 0 8px 20px -8px rgba(91, 124, 250, 0.65);
      transition: transform 0.15s ease, filter 0.15s ease;
    }

    .primary-submit:hover:not(:disabled) {
      transform: translateY(-1px);
      filter: brightness(1.06);
    }

    .primary-submit:disabled {
      opacity: 0.55;
      cursor: not-allowed;
    }

    /* Feedback banner */
    .feedback {
      display: none;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      padding: 8px 11px;
      border-radius: 11px;
      font-size: 12px;
      font-weight: 600;
      line-height: 1.4;
    }

    .feedback.show { display: flex; }

    .feedback.error {
      background: var(--av-err-bg);
      border: 1px solid var(--av-err-border);
      color: var(--av-err-text);
    }

    .feedback-retry {
      border: none;
      background: transparent;
      color: inherit;
      font-weight: 800;
      text-decoration: underline;
      cursor: pointer;
      font-size: 12px;
      padding: 0 2px;
      white-space: nowrap;
    }

    /* Success view */
    .success-view {
      display: none;
      flex-direction: column;
      gap: 12px;
      padding: 18px 16px;
      background: var(--av-ok-bg);
      border-top: 1px solid var(--av-ok-border);
      animation: av-fade-in 0.28s ease both;
    }

    .success-view.show { display: flex; }

    @keyframes av-fade-in {
      from { opacity: 0; transform: translateY(4px); }
      to { opacity: 1; transform: translateY(0); }
    }

    .success-row {
      display: flex;
      align-items: center;
      gap: 12px;
    }

    .success-icon {
      width: 44px;
      height: 44px;
      border-radius: 14px;
      background: linear-gradient(135deg, #10b981, #14b8a6);
      color: #ffffff;
      display: flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      box-shadow: 0 10px 20px -8px rgba(16, 185, 129, 0.58);
    }

    .success-copy {
      flex: 1;
      min-width: 0;
    }

    .success-title {
      font-size: 15px;
      font-weight: 800;
      color: var(--av-ok-text);
      line-height: 1.3;
    }

    .success-meta {
      margin-top: 4px;
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
      font-size: 12px;
      color: var(--av-ok-sub);
    }

    .meta-chip {
      display: inline-flex;
      align-items: center;
      padding: 2px 8px;
      border-radius: 999px;
      background: rgba(16, 185, 129, 0.14);
      font-weight: 700;
      font-size: 11px;
    }

    .reverify-btn {
      align-self: flex-start;
      border: 1px solid var(--av-ok-border);
      background: var(--av-btn-bg);
      color: var(--av-ok-text);
      border-radius: 10px;
      padding: 6px 12px;
      font-size: 12px;
      font-weight: 700;
      cursor: pointer;
      transition: all 0.16s ease;
    }

    .reverify-btn:hover {
      transform: translateY(-1px);
      border-color: #10b981;
    }

    /* Lightbox zoom modal inside Shadow DOM */
    .lightbox {
      position: fixed;
      inset: 0;
      z-index: 999999;
      display: none;
      align-items: center;
      justify-content: center;
      padding: 20px;
      background: rgba(10, 14, 28, 0.82);
      backdrop-filter: blur(6px);
      cursor: zoom-out;
    }

    .lightbox.open { display: flex; }

    .lightbox img {
      max-width: min(92vw, 820px);
      max-height: 86vh;
      border-radius: 16px;
      box-shadow: 0 24px 60px rgba(0, 0, 0, 0.55);
      background: #ffffff;
    }

    .hidden { display: none !important; }
  `;

  function escapeHtml(text) {
    return String(text || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatQuestionHtml(question) {
    const safe = escapeHtml(question);
    return safe.replace(/【([^】]+)】/g, '<span class="q-highlight">$1</span>');
  }

  function formatSeconds(ms) {
    const secs = Math.max(0.1, Number(ms || 0) / 1000);
    return `${secs.toFixed(1)}s`;
  }

  class AwmcVerifyElement extends HTMLElement {
    static formAssociated = true;

    static get observedAttributes() {
      return [
        "api-base",
        "types",
        "difficulty",
        "theme",
        "max-attempts",
        "ttl-seconds",
        "field-name",
        "auto-load",
      ];
    }

    constructor() {
      super();
      this._shadow = this.attachShadow({ mode: "open" });
      this._internals =
        typeof this.attachInternals === "function" ? this.attachInternals() : null;

      this._challenge = null;
      this._passToken = null;
      this._lastKind = null;
      this._loadedAt = 0;
      this._loading = false;
      this._submitting = false;
      this._expired = false;
      this._timerId = null;
      this._attrRefreshTimer = null;
      this._hiddenInput = null;

      this._renderBase();
    }

    connectedCallback() {
      this._syncTheme();
      this._ensureHiddenInput();
      if (this.getAttribute("auto-load") !== "false" && !this._challenge && !this._passToken) {
        this.refresh();
      }
    }

    disconnectedCallback() {
      this._stopTimer();
      if (this._attrRefreshTimer) {
        clearTimeout(this._attrRefreshTimer);
        this._attrRefreshTimer = null;
      }
    }

    attributeChangedCallback(name, oldValue, newValue) {
      if (oldValue === newValue) return;
      if (name === "theme") {
        this._syncTheme();
        return;
      }
      if (name === "field-name") {
        this._ensureHiddenInput();
        return;
      }
      if (!this.isConnected) return;
      if (
        name === "types" ||
        name === "difficulty" ||
        name === "api-base" ||
        name === "max-attempts" ||
        name === "ttl-seconds"
      ) {
        this._scheduleConfigRefresh();
      }
    }

    // ---- Public API ----

    getPassToken() {
      return this._passToken;
    }

    reset() {
      this._setPassToken(null);
      this._lastKind = null;
      return this.refresh();
    }

    async refresh() {
      if (this._loading) return;
      this._stopTimer();
      this._setPassToken(null);
      this._expired = false;
      this._loading = true;
      this._submitting = false;

      this._el.successView.classList.remove("show");
      this._el.mainBody.classList.remove("hidden");
      this._el.progressTrack.classList.remove("hidden");
      this._el.refreshBtn.disabled = true;
      this._el.refreshBtn.classList.add("spinning");
      this._el.skeleton.classList.remove("hidden");
      this._el.img.classList.add("hidden");
      this._el.overlay.classList.add("hidden");
      this._clearFeedback();
      this._setAnswerControlsDisabled(true);

      const payload = {
        types: this._parseTypes(),
        difficulty: this._getDifficulty(),
        max_attempts: this._getMaxAttempts(),
        ttl_seconds: this._getTtlSeconds(),
      };
      if (this._lastKind && payload.types.length > 1) {
        payload.exclude_kind = this._lastKind;
      }

      try {
        const resp = await fetch(`${this._getApiBase()}/api/captcha/challenge`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) {
          throw new Error(data.detail || data.message || `HTTP ${resp.status}`);
        }

        this._challenge = data;
        this._lastKind = data.kind || null;
        this._loadedAt = Date.now();
        this._renderChallenge(data);
        this._startTimer(data.ttl_seconds || 90);

        this._emit("loaded", {
          token: data.token,
          kind: data.kind,
          type: data.type,
          typeLabel: data.type_label,
          difficulty: data.difficulty,
          inputMode: data.input_mode,
          options: data.options || [],
          digits: data.digits || null,
          ttlSeconds: data.ttl_seconds,
          maxAttempts: data.max_attempts,
        });
      } catch (err) {
        this._challenge = null;
        this._el.skeleton.classList.add("hidden");
        this._showOverlay(`题目加载失败：${err && err.message ? err.message : "网络异常"}`, "重新加载");
        this._emit("failed", {
          status: "network_error",
          attemptsLeft: 0,
          message: err && err.message ? err.message : "网络异常",
          token: null,
          kind: null,
        });
      } finally {
        this._loading = false;
        this._el.refreshBtn.disabled = false;
        this._el.refreshBtn.classList.remove("spinning");
      }
    }

    // ---- Internal helpers ----

    _getApiBase() {
      const raw = (this.getAttribute("api-base") || "").trim();
      return raw.replace(/\/+$/, "");
    }

    _parseTypes() {
      const raw = (this.getAttribute("types") || "maimai,wire").trim();
      if (!raw) return ["maimai", "wire"];
      const list = raw
        .split(/[,，\s+/|]+/)
        .map((s) => s.trim().toLowerCase())
        .filter(Boolean);
      return list.length ? list : ["maimai", "wire"];
    }

    _getDifficulty() {
      const raw = (this.getAttribute("difficulty") || "medium").trim().toLowerCase();
      return DIFFICULTY_LABELS[raw] ? raw : "medium";
    }

    _getMaxAttempts() {
      const n = parseInt(this.getAttribute("max-attempts") || "1", 10);
      if (!Number.isFinite(n)) return 1;
      return Math.max(1, Math.min(5, n));
    }

    _getTtlSeconds() {
      const n = parseInt(this.getAttribute("ttl-seconds") || "90", 10);
      if (!Number.isFinite(n)) return 90;
      return Math.max(15, Math.min(600, n));
    }

    _syncTheme() {
      const theme = (this.getAttribute("theme") || "light").trim().toLowerCase();
      if (theme === "dark") {
        if (this.getAttribute("theme") !== "dark") {
          this.setAttribute("theme", "dark");
        }
      }
    }

    _ensureHiddenInput() {
      const fieldName = (this.getAttribute("field-name") || DEFAULT_FIELD_NAME).trim() || DEFAULT_FIELD_NAME;
      if (!this._hiddenInput || !this.contains(this._hiddenInput)) {
        const existing = this.querySelector('input[type="hidden"][data-awmc-verify-input="1"]');
        if (existing) {
          this._hiddenInput = existing;
        } else {
          const input = document.createElement("input");
          input.type = "hidden";
          input.setAttribute("data-awmc-verify-input", "1");
          this.appendChild(input);
          this._hiddenInput = input;
        }
      }
      this._hiddenInput.name = fieldName;
      this._hiddenInput.value = this._passToken || "";
    }

    _setPassToken(token) {
      this._passToken = token || null;
      this._ensureHiddenInput();
      if (this._hiddenInput) {
        this._hiddenInput.value = this._passToken || "";
      }
      if (this._internals && typeof this._internals.setFormValue === "function") {
        try {
          this._internals.setFormValue(this._passToken || "");
        } catch (_e) {
          // Ignore environments without form association support
        }
      }
    }

    _scheduleConfigRefresh() {
      if (this._attrRefreshTimer) {
        clearTimeout(this._attrRefreshTimer);
      }
      this._attrRefreshTimer = setTimeout(() => {
        this._attrRefreshTimer = null;
        this.refresh();
      }, 120);
    }

    _emit(eventName, detail) {
      this.dispatchEvent(
        new CustomEvent(eventName, {
          detail,
          bubbles: true,
          composed: true,
        })
      );
    }

    _renderBase() {
      this._shadow.innerHTML = `
        <style>${STYLES}</style>
        <div class="card" part="card">
          <div class="header" part="header">
            <div class="header-left">
              <span class="brand"><span class="brand-dot"></span>AWMC-Verify</span>
              <span class="pill" id="typePill">准备中</span>
              <span class="pill diff-medium" id="diffPill">中等</span>
            </div>
            <div class="header-right">
              <span class="timer-badge" id="timerBadge">--s</span>
              <button class="icon-btn" id="refreshBtn" type="button" title="换一题" aria-label="换一题">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
                  <path d="M21 12a9 9 0 1 1-2.64-6.36"/>
                  <polyline points="21 3 21 9 15 9"/>
                </svg>
              </button>
            </div>
          </div>

          <div class="progress-track" id="progressTrack">
            <div class="progress-fill" id="progressFill"></div>
          </div>

          <div class="body" id="mainBody">
            <div class="stage" id="stage">
              <div class="skeleton" id="skeleton">
                <span>正在生成舞萌防 AI 视觉题…</span>
              </div>
              <img id="challengeImg" class="hidden" alt="AWMC-Verify 视觉验证码图片" />
              <div class="stage-overlay hidden" id="overlay">
                <div class="overlay-title" id="overlayTitle">题目已过期</div>
                <button class="overlay-btn" id="overlayBtn" type="button">刷新新题</button>
              </div>
            </div>

            <div class="question-box" id="questionBox">
              <div id="questionText">正在加载人机验证题目…</div>
              <div class="q-sub">
                <span id="answerHint">点击下方快捷编号或输入答案</span>
                <span id="zoomHint">点击图片可放大</span>
              </div>
            </div>

            <div class="choice-wrap hidden" id="choiceWrap">
              <div class="choice-grid" id="choiceGrid"></div>
              <div class="manual-row">
                <input class="manual-input" id="manualInput" type="text" inputmode="numeric" autocomplete="off" placeholder="或直接输入编号回车提交" />
                <button class="manual-submit" id="manualSubmit" type="button">提交</button>
              </div>
            </div>

            <div class="digits-wrap hidden" id="digitsWrap">
              <div class="digits-tip">
                <span>✨ 观看动图，输入浮现的数字</span>
              </div>
              <div class="digits-row">
                <input class="digits-input" id="digitsInput" type="text" inputmode="numeric" autocomplete="one-time-code" placeholder="输入动图数字" />
                <button class="primary-submit" id="digitsSubmit" type="button">确认提交</button>
              </div>
            </div>

            <div class="feedback" id="feedback" role="status" aria-live="polite">
              <span id="feedbackText"></span>
              <button class="feedback-retry hidden" id="feedbackRetry" type="button">换一题</button>
            </div>
          </div>

          <div class="success-view" id="successView" part="success">
            <div class="success-row">
              <div class="success-icon" aria-hidden="true">
                <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
                  <polyline points="20 6 9 17 4 12"/>
                </svg>
              </div>
              <div class="success-copy">
                <div class="success-title">✓ 人机验证已通过</div>
                <div class="success-meta">
                  <span class="meta-chip" id="successElapsed">用时 0.0s</span>
                  <span class="meta-chip" id="successKind">AWMC-Verify</span>
                </div>
              </div>
            </div>
            <button class="reverify-btn" id="reverifyBtn" type="button">重新验证</button>
          </div>
        </div>

        <div class="lightbox" id="lightbox" role="dialog" aria-label="放大查看验证码图片">
          <img id="lightboxImg" alt="放大后的验证码图片" />
        </div>
      `;

      const $ = (id) => this._shadow.getElementById(id);
      this._el = {
        card: this._shadow.querySelector(".card"),
        typePill: $("typePill"),
        diffPill: $("diffPill"),
        timerBadge: $("timerBadge"),
        refreshBtn: $("refreshBtn"),
        progressTrack: $("progressTrack"),
        progressFill: $("progressFill"),
        mainBody: $("mainBody"),
        skeleton: $("skeleton"),
        img: $("challengeImg"),
        overlay: $("overlay"),
        overlayTitle: $("overlayTitle"),
        overlayBtn: $("overlayBtn"),
        questionText: $("questionText"),
        answerHint: $("answerHint"),
        choiceWrap: $("choiceWrap"),
        choiceGrid: $("choiceGrid"),
        manualInput: $("manualInput"),
        manualSubmit: $("manualSubmit"),
        digitsWrap: $("digitsWrap"),
        digitsInput: $("digitsInput"),
        digitsSubmit: $("digitsSubmit"),
        feedback: $("feedback"),
        feedbackText: $("feedbackText"),
        feedbackRetry: $("feedbackRetry"),
        successView: $("successView"),
        successElapsed: $("successElapsed"),
        successKind: $("successKind"),
        reverifyBtn: $("reverifyBtn"),
        lightbox: $("lightbox"),
        lightboxImg: $("lightboxImg"),
      };

      this._el.refreshBtn.addEventListener("click", () => this.refresh());
      this._el.overlayBtn.addEventListener("click", () => this.refresh());
      this._el.feedbackRetry.addEventListener("click", () => this.refresh());
      this._el.reverifyBtn.addEventListener("click", () => this.reset());

      this._el.img.addEventListener("click", () => {
        if (!this._el.img.src) return;
        this._el.lightboxImg.src = this._el.img.src;
        this._el.lightbox.classList.add("open");
      });
      this._el.lightbox.addEventListener("click", () => {
        this._el.lightbox.classList.remove("open");
      });

      this._el.manualSubmit.addEventListener("click", () => {
        this._submitAnswer(this._el.manualInput.value);
      });
      this._el.manualInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          this._submitAnswer(this._el.manualInput.value);
        }
      });

      this._el.digitsSubmit.addEventListener("click", () => {
        this._submitAnswer(this._el.digitsInput.value);
      });
      this._el.digitsInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          this._submitAnswer(this._el.digitsInput.value);
        }
      });
    }

    _renderChallenge(data) {
      const shortLabel =
        TYPE_SHORT_LABELS[data.kind] ||
        TYPE_SHORT_LABELS[data.type] ||
        data.type_label ||
        "视觉验证";
      this._el.typePill.textContent = shortLabel;

      const diff = data.difficulty || "medium";
      this._el.diffPill.textContent = data.difficulty_label || DIFFICULTY_LABELS[diff] || diff;
      this._el.diffPill.className = `pill diff-${diff}`;

      this._el.img.src = data.image_data_url;
      this._el.img.classList.remove("hidden");
      this._el.skeleton.classList.add("hidden");
      this._el.overlay.classList.add("hidden");

      this._el.questionText.innerHTML = formatQuestionHtml(data.question || "请完成下方视觉验证");
      this._el.answerHint.textContent = data.answer_hint || "";

      this._el.manualInput.value = "";
      this._el.digitsInput.value = "";

      if (data.input_mode === "digits" || data.kind === "motion") {
        this._el.choiceWrap.classList.add("hidden");
        this._el.digitsWrap.classList.remove("hidden");
        const dCount = Number(data.digits) || 4;
        this._el.digitsInput.maxLength = Math.max(6, dCount + 1);
        this._el.digitsInput.placeholder = `输入 ${dCount} 位数字`;
        this._setAnswerControlsDisabled(false);
      } else {
        this._el.digitsWrap.classList.add("hidden");
        this._el.choiceWrap.classList.remove("hidden");
        this._renderChoiceButtons(Array.isArray(data.options) ? data.options : []);
        this._setAnswerControlsDisabled(false);
      }
    }

    _renderChoiceButtons(options) {
      const grid = this._el.choiceGrid;
      grid.innerHTML = "";
      const n = options.length;
      grid.className = "choice-grid";
      if (n === 6 || n === 9) {
        grid.classList.add("cols-3");
      } else if (n === 10) {
        grid.classList.add("cols-5");
      } else if (n === 14) {
        grid.classList.add("cols-7");
      } else {
        grid.classList.add("cols-4");
      }

      options.forEach((opt) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "choice-btn";
        btn.textContent = String(opt);
        btn.dataset.answer = String(opt);
        btn.addEventListener("click", () => {
          btn.classList.add("selected");
          this._submitAnswer(String(opt));
        });
        grid.appendChild(btn);
      });
    }

    _setAnswerControlsDisabled(disabled) {
      this._el.manualInput.disabled = disabled;
      this._el.manualSubmit.disabled = disabled;
      this._el.digitsInput.disabled = disabled;
      this._el.digitsSubmit.disabled = disabled;
      const buttons = this._el.choiceGrid.querySelectorAll(".choice-btn");
      buttons.forEach((b) => {
        b.disabled = disabled;
        if (!disabled) b.classList.remove("selected");
      });
    }

    _startTimer(ttlSeconds) {
      this._stopTimer();
      const totalMs = Math.max(1000, Number(ttlSeconds || 90) * 1000);
      const deadline = Date.now() + totalMs;

      const tick = () => {
        const remainMs = Math.max(0, deadline - Date.now());
        const remainSec = Math.ceil(remainMs / 1000);
        const ratio = Math.max(0, Math.min(1, remainMs / totalMs));

        this._el.timerBadge.textContent = `${remainSec}s`;
        this._el.progressFill.style.width = `${(ratio * 100).toFixed(1)}%`;

        this._el.timerBadge.classList.remove("warn", "danger");
        this._el.progressFill.classList.remove("warn", "danger");
        if (remainSec <= 10) {
          this._el.timerBadge.classList.add("danger");
          this._el.progressFill.classList.add("danger");
        } else if (remainSec <= 20) {
          this._el.timerBadge.classList.add("warn");
          this._el.progressFill.classList.add("warn");
        }

        if (remainMs <= 0) {
          this._stopTimer();
          this._handleExpired();
        }
      };

      tick();
      this._timerId = setInterval(tick, 250);
    }

    _stopTimer() {
      if (this._timerId) {
        clearInterval(this._timerId);
        this._timerId = null;
      }
    }

    _handleExpired() {
      if (this._passToken || this._expired) return;
      this._expired = true;
      this._setAnswerControlsDisabled(true);
      this._showOverlay("本题已超时失效，请刷新获取新题", "刷新新题");
      this._emit("expired", {
        token: this._challenge ? this._challenge.token : null,
        kind: this._challenge ? this._challenge.kind : null,
        message: "验证题目已过期",
      });
    }

    _showOverlay(title, btnText) {
      this._el.overlayTitle.textContent = title;
      this._el.overlayBtn.textContent = btnText || "刷新新题";
      this._el.overlay.classList.remove("hidden");
    }

    _showFeedback(text, showRetry) {
      this._el.feedbackText.textContent = text;
      this._el.feedback.className = "feedback error show";
      if (showRetry) {
        this._el.feedbackRetry.classList.remove("hidden");
      } else {
        this._el.feedbackRetry.classList.add("hidden");
      }
    }

    _clearFeedback() {
      this._el.feedback.className = "feedback";
      this._el.feedbackText.textContent = "";
      this._el.feedbackRetry.classList.add("hidden");
    }

    _triggerShake() {
      this._el.card.classList.remove("shake");
      void this._el.card.offsetWidth;
      this._el.card.classList.add("shake");
    }

    async _submitAnswer(rawAnswer) {
      const answer = String(rawAnswer || "").trim();
      if (!answer) {
        this._showFeedback("请先选择或输入答案再提交。", false);
        this._triggerShake();
        return;
      }
      if (!this._challenge || this._loading || this._submitting || this._expired) {
        return;
      }

      this._submitting = true;
      this._clearFeedback();
      this._setAnswerControlsDisabled(true);

      const elapsedMs = Math.max(0, Date.now() - this._loadedAt);
      const token = this._challenge.token;
      const kind = this._challenge.kind;
      const publicType = this._challenge.type;

      try {
        const resp = await fetch(`${this._getApiBase()}/api/captcha/verify`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            token,
            answer,
            elapsed_ms: elapsedMs,
          }),
        });
        const data = await resp.json().catch(() => ({}));

        if (resp.ok && data.ok && data.pass_token) {
          this._stopTimer();
          this._setPassToken(data.pass_token);
          this._showSuccess(data.elapsed_ms != null ? data.elapsed_ms : elapsedMs, kind, publicType);
          this._emit("verified", {
            passToken: data.pass_token,
            token,
            kind,
            type: publicType,
            elapsedMs: data.elapsed_ms != null ? data.elapsed_ms : elapsedMs,
            expiresAt: data.pass_expires_at || null,
          });
          return;
        }

        const status = data.status || "failed";
        const msg = data.message || "验证未通过，请重试。";
        const attemptsLeft = typeof data.attempts_left === "number" ? data.attempts_left : 0;

        this._triggerShake();

        if (status === "expired") {
          this._stopTimer();
          this._expired = true;
          this._showOverlay(msg, "刷新新题");
          this._emit("expired", { token, kind, message: msg });
        } else if (status === "wrong" && attemptsLeft > 0) {
          this._showFeedback(msg, false);
          this._setAnswerControlsDisabled(false);
          if (this._challenge.input_mode === "digits") {
            this._el.digitsInput.focus();
            this._el.digitsInput.select();
          }
          this._emit("failed", { status, attemptsLeft, message: msg, token, kind });
        } else {
          this._stopTimer();
          this._showFeedback(msg, true);
          this._showOverlay(msg, "换一道新题");
          this._emit("failed", { status, attemptsLeft: 0, message: msg, token, kind });
        }
      } catch (err) {
        this._triggerShake();
        this._showFeedback("网络异常，请稍后重试。", true);
        this._setAnswerControlsDisabled(false);
        this._emit("failed", {
          status: "network_error",
          attemptsLeft: 0,
          message: err && err.message ? err.message : "网络异常",
          token,
          kind,
        });
      } finally {
        this._submitting = false;
      }
    }

    _showSuccess(elapsedMs, kind, publicType) {
      this._el.mainBody.classList.add("hidden");
      this._el.progressTrack.classList.add("hidden");
      this._el.timerBadge.textContent = "已通过";
      this._el.timerBadge.classList.remove("warn", "danger");

      const label = TYPE_SHORT_LABELS[kind] || TYPE_SHORT_LABELS[publicType] || "AWMC-Verify";
      this._el.successElapsed.textContent = `用时 ${formatSeconds(elapsedMs)}`;
      this._el.successKind.textContent = label;
      this._el.successView.classList.add("show");
    }
  }

  if (!customElements.get(TAG_NAME)) {
    customElements.define(TAG_NAME, AwmcVerifyElement);
  }

  globalScope.AwmcVerifyElement = AwmcVerifyElement;
})(typeof window !== "undefined" ? window : globalThis);
