import assert from "node:assert/strict";
import fs from "node:fs";
import { execFileSync } from "node:child_process";
import test from "node:test";
import vm from "node:vm";
import zlib from "node:zlib";


const EMPTY_DASHBOARD_DATA = {
  meetings: [],
  races: {},
  consensus: {},
  roi: {},
};

test('historical formline labels are normalized only for display', () => {
  const { buildHorseAnalysisSections } = loadTemplateFunctions();
  for (const horse of [
    { raw_text: '#### 賽績線\n弱 (強組比例: 2/9)' },
    { form_line: '弱 (強組比例: 2/9)' },
  ]) {
    const before = JSON.stringify(horse);
    const displayed = JSON.stringify(buildHorseAnalysisSections(horse));
    assert.match(displayed, /對手強度分／有效對手數: 2\/9/);
    assert.doesNotMatch(displayed, /強組比例/);
    assert.equal(JSON.stringify(horse), before);
  }
});

test('historical class_edge_unproven labels are normalized only for display', () => {
  const { buildHorseAnalysisSections, renderVerdictChips } = loadTemplateFunctions();
  for (const horse of [
    { raw_text: '#### 風險分析\n- 班底未算有壓過對手嘅把握\n- class_edge_unproven' },
    { raw_text: '⚠️ 已觸發風險標記:\n  - 班底未算有壓過對手嘅把握' },
  ]) {
    const before = JSON.stringify(horse);
    const displayed = JSON.stringify(buildHorseAnalysisSections(horse));
    assert.match(displayed, /今季未上名/);
    assert.doesNotMatch(displayed, /班底未算有壓過對手嘅把握/);
    assert.doesNotMatch(displayed, /class_edge_unproven/);
    assert.equal(JSON.stringify(horse), before);
  }
  for (const legacy of ['班底未算有壓過對手嘅把握', 'class_edge_unproven']) {
    const chips = renderVerdictChips({ risk: legacy });
    assert.match(chips, /今季未上名/);
    assert.ok(!chips.includes(legacy));
  }
});

// NBA 12-23 賽日起轉新版面；舊版面測試一律釘死喺 12-22，唔跟真實時鐘（唔係過咗日就自動變紅堵住 release）。
const NBA_OLD_LAYOUT_NOW = Date.parse('2026-12-21T14:00:00Z');
function nbaBeforeThreeLines(data) {
  const api = loadTemplateFunctions(data);
  api.setNowForTest(NBA_OLD_LAYOUT_NOW);
  return api;
}
function loadTemplateFunctions(dashboardData = EMPTY_DASHBOARD_DATA, template = null) {
  let html = template ?? fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  html = html.replace("/* __NBA_DASHBOARD_TEXT__ */", fs.readFileSync(new URL("../nba_dashboard_text.js", import.meta.url), "utf8"));
  html = html.replace('"__DATA_PLACEHOLDER__"', JSON.stringify(dashboardData).replaceAll("<", "\\u003c"));
  const scriptMatch = html.match(/<script>\s*([\s\S]*?)<\/script>/);
  assert.ok(scriptMatch, "static template script should exist");

  const storage = new Map();
  const storageApi = {
    getItem: (key) => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, String(value)),
    removeItem: (key) => storage.delete(key),
  };
  const context = vm.createContext({
    AbortSignal,
    Blob,
    DecompressionStream,
    Response,
    atob,
    Date,
    Headers,
    JSON,
    Map,
    Math,
    Number,
    Object,
    Promise,
    Set,
    String,
    URL,
    clearInterval: () => {},
    clearTimeout: () => {},
    console,
    document: {
      activeElement: null,
      addEventListener: () => {},
      getElementById: () => null,
      querySelectorAll: () => [],
    },
    fetch: async () => new Response("{}", { status: 200 }),
    localStorage: storageApi,
    sessionStorage: storageApi,
    setInterval: () => 1,
    setTimeout: () => 1,
    window: {
      addEventListener: () => {},
      location: { protocol: "https:" },
      prompt: () => null,
      scrollTo: () => {},
    },
  });
  const source = `${scriptMatch[1]}
    globalThis.__dashboardTest = {
      renderTrialModel: typeof renderTrialModel === 'function' ? renderTrialModel : null, showTrial: typeof showTrial === 'function' ? showTrial : null, getTrialStateForTest: () => [activeSport, currentView],
      renderMeetingJackpots: typeof renderMeetingJackpots === "function" ? renderMeetingJackpots : null,
      applyBenterProjection: typeof applyBenterProjection === 'function' ? applyBenterProjection : null,
      refreshBenter: typeof refreshBenter === 'function' ? refreshBenter : null, renderBenterRates,
      fbCardHtml: typeof fbCardHtml === 'function' ? fbCardHtml : null,
      renderForwardBoard: typeof renderForwardBoard === 'function' ? renderForwardBoard : null,
      renderDecisionCenter: typeof renderDecisionCenter === 'function' ? renderDecisionCenter : null,
      wcFoldContent: typeof wcFoldContent === 'function' ? wcFoldContent : null,
      wcReports: typeof wcReports === 'function' ? wcReports : null,
      wcCopyStudy: typeof wcCopyStudy === 'function' ? wcCopyStudy : null,
      featuredRows: typeof featuredRows === 'function' ? featuredRows : null,
      renderRunnerChances: typeof renderRunnerChances === 'function' ? renderRunnerChances : null,
      getRacesDataForTest: getRacesData, analysisRefFor, loadAnalysisBundle, toggleCard, toggleDimRow, setLazyForTest: (id, ctx) => LAZY_ANALYSIS_CTX.set(id, ctx), setElementForTest: (el) => { document.getElementById = () => el; }, setMeetingForTest: (m) => { selectedMeeting = m; },
      wcEvidence: typeof wcEvidence === 'function' ? wcEvidence : null,
      renderFeatured: typeof renderFeatured === 'function' ? renderFeatured : null,
      showFeatured: typeof showFeatured === 'function' ? showFeatured : null,
      renderModelProbChip: typeof renderModelProbChip === "function" ? renderModelProbChip : null, wcDevelopmentResults: typeof wcDevelopmentResults === "function" ? wcDevelopmentResults : null, renderTicketPreview: typeof renderTicketPreview === "function" ? renderTicketPreview : null, refreshFixedReceipts: typeof refreshFixedReceipts === "function" ? refreshFixedReceipts : null, renderTagChips, renderGuestJockey: typeof renderGuestJockey === 'function' ? renderGuestJockey : null, renderVerdictChips, unpackDashboardData, tennisRows, tennisTrackingFeed,
      renderAuMeetingList, renderTimeline, auDefaultMeeting, renderRaceCard, raceBoardColumns, raceBoardColumnsPhone, renderDashboard: typeof renderDashboard === 'function' ? renderDashboard : null,
      setNowForTest: (ms) => { dashboardNow = () => ms; },
      setTimelineFilter, toggleTimelinePast, toggleAuPin,
      restoreTennisView, tennisStats, tennisPnl, tennisSelectRows, tennisRenderBets, tennisLoadMore, setTennisFilter, renderTennisWorkspace, loadSportsBetLedger,
      setTennisQueryForTest: (query) => { tennisSearch = query; },
      setTennisLimitForTest: (limit) => { tennisLimit = limit; },
      wcLeaderPair, nbaDayStrip: typeof nbaDayStrip === 'function' ? nbaDayStrip : undefined, nbaOuSgmSection: typeof nbaOuSgmSection === 'function' ? nbaOuSgmSection : undefined, nbaSgmBufferSection: typeof nbaSgmBufferSection === 'function' ? nbaSgmBufferSection : undefined, nbaFeaturedSlips, nbaFeaturedCard, renderHkjcInsights, setInsights, showInsights, saveRacingView, restoreRacingView, nbaStats, nbaRecords, nbaRenderBets, nbaDashboard, nbaSelectRows, nbaPeriodsNow, nbaPeriodRange, nbaRenderMonths, nbaShortDate, nbaJersey,
      nbaShouldAutoRefresh, racingShouldAutoRefresh, checkForNewSnapshot, setNbaPeriod, setSportsTab,
      setPendingBetSyncForTest: (value) => { hasPendingCommittedChanges = value; }, reloadSnapshot, restoreNbaTrackingView,
      getSportsTabForTest: () => activeSportsTab,
      setFetchForTest: (fn) => { fetch = fn; },
      setReloadForTest: (fn) => { window.location.reload = fn; },
      resetSnapshotClockForTest: () => { lastSnapshotCheckAt = 0; },
      setVisibilityForTest: (value) => { document.visibilityState = value; },
      setFocusedElementForTest: (value) => { document.activeElement = value; },
      setSeenAutoVersionForTest: (value) => { sessionStorage.setItem('wc_nba_auto_version', value); },
      calcProfit,
      pfPeriod, pfSum, pfCumulativeChart, setWidthForTest: (width) => { window.innerWidth = width; }, renderPortfolioWorkspace, renderDailyProblemBoard, lbFollow: typeof lbFollow === 'function' ? lbFollow : null, renderLearningBoard,
      setPortfolioForTest: (value) => { portfolioSnapshot = value; },
      setPfViewForTest: (granularity, offset = 0) => { pfGranularity = granularity; pfOffset = offset; },
      mergeBetStateMaps, pullBettingStateFromCloud, pushBettingStateToCloud,
      setBetState, saveBetStateMap, commitBetsToDatabase, roiGroupStats,
      setAlertForTest: fn => { globalThis.alert = fn; },
      renderSilk: typeof renderSilk === "function" ? renderSilk : null,
      hkjcHorseProfileUrl,
      getRaceBettingCandidates,
      renderSingleAnalystView,
      renderBetCard,
      renderMobileRoiRecord,
      renderDesktopRoiHorse,
      isBetRaceExpanded,
      toggleBetRace,
      setCurrentViewForTest: (view) => { currentView = view; },
      renderDashboard,
      loadBettingState,
      showSport,
      setSelectedMeetingForTest: (meeting) => { selectedMeeting = meeting; },
      setRoiLedgerForTest: (records) => { roiLedger = records; },
      setRoiRegionForTest: (region) => { roiRegionFilter = region; },
      setActiveRegionForTest: (region) => { activeRegion = region; roiRegionFilter = region; },
      regionMeetings: typeof regionMeetings === "function" ? regionMeetings : null,
      normaliseSportKey: typeof normaliseSportKey === "function" ? normaliseSportKey : null,
      setLocalStorageForTest: (key, value) => { localStorage.setItem(key, JSON.stringify(value)); },
      getFilteredROI,
      roiSeasonOf: typeof roiSeasonOf === "function" ? roiSeasonOf : null,
      roiClassName: typeof roiClassName === "function" ? roiClassName : null,
      roiTrackName: typeof roiTrackName === "function" ? roiTrackName : null,
      roiBreakdowns: typeof roiBreakdowns === "function" ? roiBreakdowns : null,
      renderRoiSeasonLedger: typeof renderRoiSeasonLedger === "function" ? renderRoiSeasonLedger : null,
      renderRoiBoard: typeof renderRoiBoard === "function" ? renderRoiBoard : null,
      toggleRoiAllPeople: typeof toggleRoiAllPeople === "function" ? toggleRoiAllPeople : null,
      renderHorseCard,
      renderAuFullTimeStatus,
      renderDimensionStrip: typeof renderDimensionStrip === "function" ? renderDimensionStrip : null,
      renderTrackworkTimeline: typeof renderTrackworkTimeline === "function" ? renderTrackworkTimeline : null,
      renderRunStyleOutlook: typeof renderRunStyleOutlook === "function" ? renderRunStyleOutlook : null,
      l200cNotes: typeof l200cNotes === "function" ? l200cNotes : null, ratingManageNotes: typeof ratingManageNotes === "function" ? ratingManageNotes : null, renderParlayPreview: typeof renderParlayPreview === "function" ? renderParlayPreview : null, renderHkjcRaceSummary: typeof renderHkjcRaceSummary === "function" ? renderHkjcRaceSummary : null,
      hkjcScenarioRows: typeof hkjcScenarioRows === "function" ? hkjcScenarioRows : null,
      hkjcInraceBias: typeof hkjcInraceBias === "function" ? hkjcInraceBias : null,
      HKJC_SCENARIO: typeof HKJC_SCENARIO === "object" ? HKJC_SCENARIO : null,
      renderHkjcRanking: typeof renderHkjcRanking === "function" ? renderHkjcRanking : null,
      HKJC_RANKING_CACHE: typeof HKJC_RANKING_CACHE === "object" ? HKJC_RANKING_CACHE : null,
      buildHorseAnalysisSections,
      parseChronologySeries,
      renderChronologySeries,
      formatRichSection,
      renderDataReadoutItem,
      renderSubScoreDetails,
      sanitizeBattlefieldOverviewText,
      splitBattlefieldRacePattern,
      renderBattlefieldOverview,
      parseBattlefieldOverview,
      speedMapSvgFromTable,
      renderTrackGeometry,
      renderSportsWorkspace: typeof renderSportsWorkspace === "function" ? renderSportsWorkspace : null,
      renderHistoryCard: typeof renderHistoryCard === "function" ? renderHistoryCard : null,
      renderInlineBetDraft: typeof renderInlineBetDraft === "function" ? renderInlineBetDraft : null,
      calculateSportsRoi: typeof calculateSportsRoi === "function" ? calculateSportsRoi : null,
      setSportsLedgerForTest: (records) => { sportsBetLedger = records; },
      setSportsTabForTest: (tab) => { activeSportsTab = tab; },
      setSportsTab: typeof setSportsTab === "function" ? setSportsTab : null,
      getInitialSportFromUrl: typeof getInitialSportFromUrl === "function" ? getInitialSportFromUrl : null,
      sportsBetDraftFromSource: typeof sportsBetDraftFromSource === "function" ? sportsBetDraftFromSource : null,
      setLocationSearchForTest: (search) => { window.location.search = search; },
      isNewerSnapshot: typeof isNewerSnapshot === "function" ? isNewerSnapshot : null,
      formatSnapshotStamp: typeof formatSnapshotStamp === "function" ? formatSnapshotStamp : null,
      formatSydneyStamp: typeof formatSydneyStamp === "function" ? formatSydneyStamp : null,
      sportsPickLines: typeof sportsPickLines === "function" ? sportsPickLines : null,
      sportsLegParts: typeof sportsLegParts === "function" ? sportsLegParts : null,
      sportsAnalysisCards: typeof sportsAnalysisCards === "function" ? sportsAnalysisCards : null,
      sportsHistory: typeof sportsHistory === "function" ? sportsHistory : null,
      renderSportsHistory: typeof renderSportsHistory === "function" ? renderSportsHistory : null,
      hasLiveSportsFeed: typeof hasLiveSportsFeed === "function" ? hasLiveSportsFeed : null,
      sportsFeedExpired: typeof sportsFeedExpired === "function" ? sportsFeedExpired : null,
      sportsReferencePicks: typeof sportsReferencePicks === "function" ? sportsReferencePicks : null,
      calibrationBadge: typeof calibrationBadge === "function" ? calibrationBadge : null,
      dataRouteFor: typeof dataRouteFor === "function" ? dataRouteFor : null,
      renderDimensionBody: typeof renderDimensionBody === "function" ? renderDimensionBody : null,
      RECENT_RUNS_BY_CARD: typeof RECENT_RUNS_BY_CARD !== "undefined" ? RECENT_RUNS_BY_CARD : null,
    };
  `;
  vm.runInContext(source, context);
  return context.__dashboardTest;
}

test("raw template explains that a generated dashboard must be opened", () => {
  const html = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  assert.match(html, /呢個係 Dashboard 原始模板/);
  assert.match(html, /Open Dashboard\.html/);
});

test("評分與經驗 (renamed from 級數優勢) routes its fact row; old meetings still route", () => {
  const { dataRouteFor } = loadTemplateFunctions();
  assert.equal(dataRouteFor("評分與經驗", "評分 / 經驗背景"), "經驗與季內分");
  assert.equal(dataRouteFor("級數優勢", "班次 / 評分背景"), "班次分");
});

test("dimension strip reconciles to the raw score; score ledger is gone", () => {
  const { renderDimensionStrip } = loadTemplateFunctions();
  const html = renderDimensionStrip({
    score_raw_total: 66.50,
    score_adjustments: [{ key: "sip_boost", label: "SIP 輕磅好檔修正", raw: 1.0 }],
    dimension_details: [
      { name: "檔位與走位", score: 70, weight_pct: 50, impact: 3.0, ranking_weighted: true },
      { name: "騎練訊號", score: 66, weight_pct: 50, impact: 2.5, ranking_weighted: true },
    ],
  });
  assert.match(html, /原始總分 <b>66\.50<\/b>/);
  assert.match(html, /各維度影響 5\.50/);
  assert.match(html, /SIP 輕磅好檔修正 \+1\.0/);
  // impact comes from the engine (raw ruler), not display score × weight
  assert.match(html, /\+<b>3\.0<\/b>/);
  const template = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  assert.doesNotMatch(template, /renderScoreLedger|查看全部評分|場內百分位/);
});

test("dimension bars follow the dimension score, not its contribution", () => {
  const { renderDimensionStrip } = loadTemplateFunctions();
  const html = renderDimensionStrip({
    dimension_details: [
      { name: "檔位與走位", score: 50, weight_pct: 27.4, impact: -2.0, ranking_weighted: true },
      { name: "同程表現", score: 75.8, weight_pct: 2, impact: 0.3, ranking_weighted: true },
    ],
  });
  // 75.8 − 60 = 15.8 of a 40-point half-track → 19.75%; the +0.3 impact stays as the number
  assert.match(html, /left:50%;width:19\.75%;background:#059669/);
  assert.match(html, /right:50%;width:12\.5%;background:#DC2626/);
  assert.match(html, /\+<b>0\.3<\/b>/);
  assert.match(html, /條長 = 維度分數/);
});

test("reconciliation line uses the typical-horse baseline when the engine gives one", () => {
  const { renderDimensionStrip } = loadTemplateFunctions();
  const html = renderDimensionStrip({
    score_raw_total: 65.0, score_impact_baseline: 63.5,
    dimension_details: [{ name: "級數優勢", score: 58.5, weight_pct: 14.3, impact: -0.2, ranking_weighted: true },
                        { name: "檔位與走位", score: 70, weight_pct: 27.4, impact: 1.7, ranking_weighted: true }],
  });
  assert.match(html, /＝ 典型馬 63\.50 \+ 各維度影響 1\.50/);
});

test("horse card preview shows the total score", () => {
  const { renderHorseCard } = loadTemplateFunctions();
  const html = renderHorseCard({ horse_number: 1, horse_name: "嘉嘉友福", final_grade: "B",
                                 ability_score: 70.1, score_raw_total: 65.8391, dimension_details: [] });
  assert.match(html, /總分 <b>70\.1<\/b>/);
  assert.match(html, /原始總分 65\.84/);
});

test("template ships the head tags iOS needs to install it as a standalone app", () => {
  const html = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  // Without viewport-fit=cover every env(safe-area-inset-*) below resolves to 0
  // and the fixed bottom bars sit under the iPhone home indicator.
  assert.match(html, /<meta name="viewport" content="[^"]*viewport-fit=cover/);
  assert.match(html, /<link rel="manifest" href="manifest\.webmanifest">/);
  assert.match(html, /<meta name="apple-mobile-web-app-capable" content="yes">/);
  assert.match(html, /<link rel="apple-touch-icon" href="icon-180\.png">/);
  assert.match(html, /<meta name="theme-color" content="#1E40AF">/);
  // Relative, not root-absolute: the same HTML is opened off disk as
  // "Open Dashboard.html", where a leading "/" would break.
  assert.doesNotMatch(html, /href="\/(?:manifest\.webmanifest|icon-\d+\.png)"/);
  // file:// has no service worker; registering there throws.
  assert.match(html, /navigator\.serviceWorker && window\.location\.protocol !== 'file:'/);
  // viewport-fit=cover also extends the viewport up behind the status bar, so the
  // header must pay the top inset or the title sits under the Dynamic Island.
  assert.match(html, /\.app-header \{ padding-top: calc\(var\(--space-m\) \+ env\(safe-area-inset-top\)\); \}/);
  assert.match(html, /\.app-header \{ flex-wrap:wrap; justify-content:space-between;[^}]*env\(safe-area-inset-top\)/);
});

test("mobile bottom tab bar carries every sport and stacks above the betting bar", () => {
  const html = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  for (const sport of ["hkjc", "au", "nba", "tennis"]) {
    assert.match(html, new RegExp(`id="tabbar-${sport}"[^>]*onclick="showSport\\('${sport}'\\)"`));
  }
  assert.match(html, /id="tabbar-portfolio"/);
  // 試驗模型喺香港同澳洲分頁入面、ROI 隔籬，唔係頂層分類
  assert.doesNotMatch(html, /id="(?:tabbar|sport)-trial"/);
  assert.match(html, /id="nav-roi"[^\n]*\n\s*<a href="#" id="nav-trial"[^>]*onclick="showTrial\(\)/);
  assert.match(html, /trialNav\.style\.display = \['hkjc', 'au'\]\.includes\(activeRegion\)/);
  // render() has to drive both navs off the same active sport.
  assert.match(html, /const tab = document\.getElementById\(`tabbar-\$\{sport\}`\);/);
  assert.match(html, /aria-current/);
  // The tab bar owns the bottom edge; the betting bar and back-to-top stack off
  // --tabbar-total so nothing overlaps the tab bar or the home indicator.
  assert.match(html, /:root \{ --tabbar-h: 0px; --tabbar-total: 0px; \}/);
  assert.match(html, /--tabbar-total: calc\(88px \+ env\(safe-area-inset-bottom\)\)/);
  assert.match(html, /\.bp-bar--fixed \{ position: fixed; bottom: var\(--tabbar-total\)/);
  assert.match(html, /\.app-main \{ padding-bottom: calc\(92px \+ var\(--tabbar-total\)\); \}/);
  assert.match(html, /\.back-to-top \{ bottom: calc\(72px \+ var\(--tabbar-total\)\)/);
  // Desktop keeps the header switcher; mobile swaps it for the tab bar so the
  // two never both show.
  assert.match(html, /\.app-bottom-nav \{ display: none; \}/);
  assert.match(html, /\.sport-switcher \{ display: none; \}/);
});

test("snapshot staleness only prompts for a strictly newer build", () => {
  const { isNewerSnapshot } = loadTemplateFunctions();
  const loaded = "2026-07-30T22:45:21";
  assert.equal(isNewerSnapshot("2026-07-31T09:12:00", loaded), true);
  // Equal must not prompt — that is the normal steady state on every foreground.
  assert.equal(isNewerSnapshot(loaded, loaded), false);
  // Older must not prompt: a stale Cloudflare edge copy would otherwise send the
  // user into a reload that brings back the very snapshot they already have.
  assert.equal(isNewerSnapshot("2026-07-29T08:00:00", loaded), false);
  for (const junk of [undefined, null, 42, {}, []]) {
    assert.equal(isNewerSnapshot(junk, loaded), false);
    assert.equal(isNewerSnapshot("2026-07-31T09:12:00", junk), false);
  }
});

test("snapshot stamp is string-sliced so a timezone-less build time never shifts", () => {
  const { formatSnapshotStamp } = loadTemplateFunctions();
  assert.equal(formatSnapshotStamp("2026-07-30T22:45:21"), "07-30 22:45");
  // 22:45 must stay 22:45 — parsing this as a Date would re-interpret it as UTC
  // and slide the displayed time by the local offset.
  assert.match(formatSnapshotStamp("2026-01-01T00:30:00"), /^01-01 00:30$/);
  for (const junk of ["", "not-a-date", undefined, null]) {
    assert.equal(formatSnapshotStamp(junk), "—");
  }
});

test("standalone mode has a reload path and a new-analysis notice", () => {
  const html = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  // Installed as a PWA there is no address bar, so the only way out of a stale
  // snapshot is an in-page control.
  assert.match(html, /id="snapshot-refresh"[^>]*onclick="reloadSnapshot\(\)"/);
  assert.match(html, /id="snapshot-stamp"/);
  assert.match(html, /id="update-pill"[^>]*hidden/);
  assert.match(html, /onclick="dismissUpdatePill\(\)"/);
  // 369-byte manifest, not the 1.3MB snapshot.
  assert.match(html, /'deploy-manifest\.json'/);
  assert.match(html, /fetch\(SNAPSHOT_MANIFEST_URL, \{ cache: 'no-store' \}\)/);
  // iOS resumes a suspended PWA without re-navigating; this is the only hook
  // that catches "backgrounded since yesterday".
  assert.match(html, /document\.addEventListener\('visibilitychange'/);
  assert.match(html, /document\.visibilityState === 'visible'\) checkForNewSnapshot\(\)/);
  // Dismissing one notice must not suppress the next deploy's notice.
  assert.match(html, /updatePillDismissedFor === remoteGeneratedAt/);
  // The pill has to clear the betting bar on mobile, not cover 匯入投注記錄.
  assert.match(html, /\.update-pill \{ bottom: calc\(100px \+ var\(--tabbar-total\)\)/);
});

test("pwa bundle has a standalone manifest and a service worker that never caches /api", () => {
  const manifest = JSON.parse(
    fs.readFileSync(new URL("../pwa/manifest.webmanifest", import.meta.url), "utf8"),
  );
  assert.equal(manifest.display, "standalone");
  assert.equal(manifest.start_url, "./");
  assert.equal(manifest.theme_color, "#1E40AF");
  assert.ok(
    manifest.icons.some((icon) => icon.sizes === "512x512" && icon.purpose === "maskable"),
    "needs a maskable 512 icon for Android adaptive masks",
  );
  for (const icon of manifest.icons) {
    assert.ok(
      fs.existsSync(new URL(`../pwa/${icon.src}`, import.meta.url)),
      `manifest references a missing icon: ${icon.src}`,
    );
  }

  const sw = fs.readFileSync(new URL("../pwa/sw.js", import.meta.url), "utf8");
  // Serving a cached /api response would silently show wrong money.
  assert.match(sw, /url\.pathname\.startsWith\("\/api\/"\)\) return;/);
  assert.match(sw, /request\.mode === "navigate"/);
  assert.match(sw, /self\.clients\.claim\(\)/);
  // The silks are cross-origin; without them an offline racecard loses every colour cue.
  assert.match(sw, /"images\.puntcdn\.com"/);
  assert.match(sw, /RUNTIME_CACHE_HOSTS\.includes\(url\.hostname\)/);
});

test("cache-first navigation is paired with an eviction on manual reload", () => {
  const sw = fs.readFileSync(new URL("../pwa/sw.js", import.meta.url), "utf8");
  const html = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  // Cache-first: the cached shell is consulted before the network.
  const navBlock = sw.slice(sw.indexOf('request.mode === "navigate"'), sw.indexOf('Rule 3'));
  assert.ok(
    navBlock.indexOf("cache.match") < navBlock.indexOf("fetch(request)"),
    "navigation must check the cache before hitting the network",
  );
  // Cache-first is only safe because the reload path evicts the shell first —
  // otherwise the refresh button hands back the snapshot it is meant to replace.
  assert.match(html, /async function reloadSnapshot\(\)/);
  assert.match(html, /cache\.delete\(req\)/);
  assert.match(html, /window\.location\.reload\(\)/);
  // The shell must be identified by the cached RESPONSE's content-type. The Cache API
  // reads every stored request back as mode 'no-cors', so keying eviction on
  // mode === 'navigate' silently never matches, and keying on pathname '/' alone
  // misses the shell whenever it was opened as '/index.html'.
  assert.match(html, /content-type[\s\S]{0,40}includes\('text\/html'\)/);
  assert.doesNotMatch(html, /req\.mode === 'navigate'/);
  // And the version has to move, or activate() keeps the old strategy's cache.
  // Asserted as a pattern rather than a pinned literal: a pinned version fails
  // on exactly the change it is asking for (bumping when the strategy changes),
  // which is what happened when /analysis/ caching was added in v3.
  assert.match(sw, /const CACHE_VERSION = "wongchoi-v\d+"/);
});

test("dashboard overview renders every race of an eleven-race meeting as a race card", () => {
  const meeting = { date: "2026-07-15", venue: "HappyValley", region: "hkjc", analysts: ["Kelvin"] };
  const races = Array.from({ length: 11 }, (_, index) => ({
    race_number: index + 1,
    distance: `${1200 + index * 100}m`,
    race_class: `第${index + 1}班`,
    horses_count: 12,
  }));
  const dashboardData = {
    meetings: [meeting],
    races: {
      "2026-07-15|HappyValley": {
        meeting,
        races_by_analyst: { Kelvin: races },
      },
    },
    consensus: {},
    roi: {},
  };
  const { renderDashboard, setSelectedMeetingForTest } = loadTemplateFunctions(dashboardData);

  setSelectedMeetingForTest(meeting);
  const html = renderDashboard();

  assert.match(html, /meeting-card--hkjc/);
  assert.match(html, /meeting-card__flag" aria-hidden="true">🇭🇰/);
  assert.match(html, /meeting-card__country">Hong Kong/);
  assert.doesNotMatch(html, /meeting-card__region-code/);
  assert.doesNotMatch(html, /meeting-card__region-name/);
  assert.match(html, /meeting-card__venue">Happy Valley/);
  assert.match(html, /<span>11 場<\/span>/);
  assert.doesNotMatch(html, /meeting-card__analysts/);
  assert.doesNotMatch(html, />Kelvin</);
  assert.match(html, /race-overview-header/);
  assert.match(html, /全部 11 場 · 點擊查看詳細分析/);
  // 2026-10-31: centred tiles became left-aligned cards that wrap (the class
  // line was cut to "1500m T…" when eleven tiles shared one row).
  assert.match(html, /class="rboard"/);
  assert.equal((html.match(/class="rcard[ "]/g) || []).length, 11);
  assert.match(html, /第11班/);
});

test("battlefield overview removes auto-position summary and trims ranking columns", () => {
  const { sanitizeBattlefieldOverviewText, renderBattlefieldOverview } = loadTemplateFunctions();
  const source = `[第一部分] 🗺️ 戰場全景

| 項目 | 內容 |
|:---|:---|
| 賽事格局 | 第四班 / 1200mm / HKJC |
| **賽事類型** | **\`[HKJC Wong Choi Auto Python 7D]\`** |
| 天氣 / 場地 | 好地 |
| 分析邊界 | 不使用即市資料 |

**📍 Auto 走位與檔位摘要（不含節奏預測）:**
- 場次: 第 4 場
- 出馬數: 12
- 檔位分較高: 3 匹馬
- 資料完整度較高: 3 匹馬
- Consistency Shadow: 未啟用

**📊 全場綜合戰力排名**

| 排名 | 馬號 | 馬名 | 綜合戰力分 | Grade | 資料完整度 | 風險分 | 情境標記 |
|---:|---:|---|---:|---|---:|---:|---|
| 1 | 5 | 日馳千里 | 67.8 | B- | 83.0 | 67.0 | 模型首選 |
| 2 | 7 | 升升雙息 | 67.8 | B- | 83.0 | 70.0 |  |`;

  const sanitized = sanitizeBattlefieldOverviewText(source);
  const html = renderBattlefieldOverview(source, [{
    horse_number: 5,
    horse_name: "日馳千里",
    horse_name_en: "GIANT LEAP",
    silk_url: "https://example.test/silks/5.png",
  }]);

  assert.doesNotMatch(sanitized, /Auto 走位與檔位摘要|檔位分較高|資料完整度較高|Consistency Shadow/);
  assert.doesNotMatch(html, /賽事類型|天氣 \/ 場地|分析邊界|資料完整度|風險分|情境標記/);
  assert.doesNotMatch(html, /\*\*|1200mm/);
  assert.match(html, /battlefield__race-pattern/);
  assert.match(html, /班次[\s\S]*第四班/);
  assert.match(html, /路程[\s\S]*1200m/);
  assert.match(html, /賽區[\s\S]*香港/);
  assert.match(html, /battlefield-ranking__score/);
  assert.match(html, /日馳千里/);
  assert.match(html, /GIANT LEAP/);
  assert.match(html, /https:\/\/example\.test\/silks\/5\.png/);
  assert.equal((html.match(/<th>/g) || []).length, 5);
});

test("race detail removes duplicate Top Picks panels", () => {
  const template = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  const reactPage = fs.readFileSync(new URL("../frontend/src/pages/RaceDetailPage.jsx", import.meta.url), "utf8");
  assert.doesNotMatch(template, /🏆 Top Picks|Top Picks 對比|暫無 Top Picks/);
  assert.doesNotMatch(reactPage, /🏆 Top Picks|Top Picks 對比|暫無 Top Picks/);
});

test("long horse analysis shows every data row and every expanded section", () => {
  const { renderHorseCard, buildHorseAnalysisSections } = loadTemplateFunctions();
  const dataReadout = [
    { band: "➖", label: "評分走勢", value: "38分", trend: "降班", reason: "長理由一" },
    { band: "✅", label: "段速表現", value: "優勢", trend: "+3.0", reason: "長理由二" },
    { band: "➖", label: "休養", value: "21日", trend: "正常", reason: "長理由三" },
    { band: "➖", label: "檔位", value: "4檔", trend: "合適", reason: "長理由四" },
    { band: "➖", label: "路程", value: "1650m", trend: "合適", reason: "長理由五" },
    { band: "⚠️", label: "配備變動", value: "除眼罩", trend: "留意", reason: "長理由六" },
  ];
  const horse = {
    horse_number: 4,
    horse_name: "多利神駒",
    horse_name_en: "OUR LUCKY GLORY",
    silk_url: "https://example.test/G292.gif",
    final_grade: "B-",
    data_readout: dataReadout,
    raw_text: "## 核心分析\n步速合適。\n## 風險\n配備有變。\n## 結論\n值得留意。\n## 數據判讀\n重複數據內容。\n## 評級矩陣\n第一段評級。\n##### 細節標題\n細節內容。\n## 評級矩陣\n第二段評級。",
  };

  const sections = buildHorseAnalysisSections(horse);
  assert.equal(sections[0].title, "結論");
  // 數據判讀 moved off the preview card and became a chapter of 完整分析
  // (2026-09-02): the ranking-matrix strip now says what the card version said.
  // It is kept as a chapter rather than dropped, or the readout would vanish
  // entirely on this fallback path.
  assert.equal(sections.length, 5);
  assert.equal(sections.filter((section) => section.title === "評級矩陣").length, 1);
  const readoutSection = sections.find((section) => section.title === "數據判讀");
  assert.ok(readoutSection, "數據判讀 should survive as a chapter");
  assert.equal(readoutSection.rows.length, 6, "the chapter carries the structured rows");
  assert.match(sections.find((section) => section.title === "評級矩陣").content, /第一段評級。[\s\S]*第二段評級。/);

  const html = renderHorseCard(horse, 1);
  // The rows still render through renderDataReadout -- inside the document now,
  // collapsed behind its own toggle, rather than on the card.
  assert.match(html, /data-readout--complete/);
  // Bound the check to the preview half of the card: a greedy [\s\S]* would
  // match the readout inside 完整分析 further down and always "fail".
  const previewHalf = html.split("horse-card__expand-btn")[0];
  assert.doesNotMatch(previewHalf, /data-readout/);
  assert.equal((html.match(/data-readout__item/g) || []).length, 6);
  assert.doesNotMatch(html, /長理由六/);
  assert.equal((html.match(/data-readout__reason/g) || []).length, 5);
  assert.doesNotMatch(html, /data-readout__more|另有 \d+ 項/);
  assert.match(html, /horse-silk horse-silk--sm/);
  assert.match(html, /https:\/\/example\.test\/G292\.gif/);
  assert.match(html, /horse-card__expand-btn" aria-expanded="false"/);
  assert.match(html, /5 個章節/);
  assert.match(html, /analysis-document/);
  assert.doesNotMatch(html, /analysis-document__nav|章節<\/span>/, "章節側欄已剷（Kelvin 2026-11-18）");
  assert.match(html, /rich-heading rich-heading--5">細節標題/);
  assert.equal((html.match(/analysis-document__section analysis-document__section--/g) || []).length, 5);
  assert.match(html, /全部內容已展開/);
  assert.doesNotMatch(html, /<details|analysis-topic|syncAnalysisAccordion|數據明細|重複數據內容/);
});

test("odd data readout item spans both desktop columns", () => {
  const css = fs.readFileSync(new URL("../frontend/src/index.css", import.meta.url), "utf8");
  assert.match(css, /\.data-readout__item:last-child:nth-child\(odd\)\s*\{\s*grid-column:\s*1 \/ -1;/);
});

test("data readout splits detail rows, labels trainer-jockey stats, and removes repeated equipment text", () => {
  const { renderHorseCard } = loadTemplateFunctions();
  const html = renderHorseCard({
    horse_number: 4,
    horse_name: "多利神駒",
    data_readout: [
      {
        band: "➖",
        label: "評分走勢",
        value: "今仗38分",
        trend: "降班",
        reason: "上仗第四班→今仗第五班；今仗38分、較上仗40分 -2；季初評分49；近三季最高63·最低40",
      },
      {
        band: "➖",
        label: "騎練組合",
        value: "巴度／蘇偉賢",
        trend: "中性",
        reason: "今仗換上巴度，惟與此馬 5仗0勝2上名、平均4.6名，拍檔31仗勝率6%、上名率26%",
      },
      {
        band: "⚠️",
        label: "配備變動",
        value: "戴上繫舌帶、開縫眼罩；除下--",
        trend: "配備有變",
        reason: "戴上繫舌帶、開縫眼罩；除下--",
      },
    ],
  });

  assert.match(html, /<span>季初評分49<\/span><span>近三季最高63·最低40<\/span>/);
  assert.match(html, /<span>騎練拍檔31仗勝率6%、上名率26%<\/span>/);
  assert.equal((html.match(/戴上繫舌帶、開縫眼罩/g) || []).length, 1);
  assert.doesNotMatch(html, /(?:戴上|除下)--/);
});

test("sectional and pace timelines display oldest to latest without changing the verdict", () => {
  const { parseChronologySeries, renderChronologySeries, formatRichSection, renderDataReadoutItem } = loadTemplateFunctions();
  const parsed = parseChronologySeries("23.39→22.86→24.83→23.55→22.82→22.56 → 趨勢: 衰退中 ⚠️");

  assert.deepEqual([...parsed.points], ["22.56", "22.82", "23.55", "24.83", "22.86", "23.39"]);
  assert.equal(parsed.trend, "衰退中 ⚠️");

  const l400 = renderChronologySeries("23.39→22.86→24.83→23.55→22.82→22.56 → 趨勢: 衰退中 ⚠️", "L400");
  assert.match(l400, /最舊 → 最新/);
  assert.ok(l400.indexOf("22.56s") < l400.indexOf("23.39s"));
  assert.match(l400, /較舊 3 仗平均[\s\S]*22\.98s/);
  assert.match(l400, /最新 3 仗平均[\s\S]*23\.69s/);
  assert.match(l400, /衰退中/);

  const pace = renderChronologySeries("+0.00s→+0.34s[偏快]→+1.74s[偏快]→+0.34s→+0.94s[偏快]→+0.64s", "步速修正");
  assert.ok(pace.indexOf("+0.64s") < pace.indexOf("+0.00s"));
  assert.match(pace, /最新 3 仗平均[\s\S]*\+0\.69s/);

  const rich = formatRichSection(`- **L400 / 能量趨勢:**
- 23.39
- 23.39→22.86→24.83→23.55→22.82→22.56 → 趨勢: 衰退中 ⚠️
- 97→91→79→95→93→92 → 趨勢: 下降 ⚠️
- **步速修正:**
- +0.00s→+0.34s[偏快]→+1.74s[偏快]→+0.34s→+0.94s[偏快]→+0.64s
- ➖ 步速修正後接近平均 (近 3 仗修正平均: +0.69s)`);
  assert.match(rich, /L400 與能量走勢/);
  assert.equal((rich.match(/class="chronology"/g) || []).length, 3);
  assert.match(rich, /chronology__verdict/);
  const firstTrack = rich.match(/chronology__track">([\s\S]*?)<\/div>/)?.[1] || '';
  assert.ok(firstTrack.indexOf("22.56s") < firstTrack.indexOf("23.39s"));

  const futureRich = formatRichSection(`- L400 走勢（最舊 → 最新）: 22.56 → 22.82 → 23.39 → 趨勢: 衰退中 ⚠️
- 步速修正偏差（最舊 → 最新）: +0.64s → +0.34s → +0.00s`);
  assert.equal((futureRich.match(/class="chronology"/g) || []).length, 2);
  assert.ok(futureRich.indexOf("22.56s") < futureRich.indexOf("23.39s"));

  // EXP-20261112-13：「步速修正」改名「輸頭馬差距」（數值係輸頭馬秒數）；L400 負磅換算同對馬會標準唔可以當走勢串。
  const marginRich = formatRichSection(`- **輸頭馬差距:**
- （最舊 → 最新）1.19s[極慢]→0.55s[偏慢]→0.43s→0.21s[偏快]
- ➖ 輸頭馬中等（0.3–0.8 秒） (近 3 仗平均輸頭馬 0.55 秒)
- L400 負磅換算: 上仗 23.27s（1650m 負 110 磅）；今仗負 133 磅，重 23 磅 × 0.016 秒 ＝ +0.37s；入分用 23.64s
- 對馬會標準（未入分）: 近 6 仗加權：對標準 +0.56s｜扣步速 +0.31s｜再換算今仗負磅 +0.35s（越細越快；未入分，forward 觀察中）`);
  assert.match(marginRich, /rich-subheading">輸頭馬差距</);
  assert.equal((marginRich.match(/class="chronology"/g) || []).length, 1);
  assert.match(marginRich, /秒數越低越好/);
  assert.match(marginRich, /入分用 23\.64s/);
  assert.match(marginRich, /再換算今仗負磅/);
  assert.doesNotMatch(marginRich, /\+0\.\d+s<\/span>[\s\S]*最新 3 仗平均[\s\S]*\+/);

  const preview = renderDataReadoutItem({
    band: "⚠️",
    label: "段速趨勢",
    value: "23.39→22.56s",
    trend: "衰退中",
  });
  assert.match(preview, /最舊 22\.56s → 最新 23\.39s · 衰退中/);
});


test("newer local odds draft survives a stale cloud pull", () => {
  const { mergeBetStateMaps } = loadTemplateFunctions();
  const key = "bet|2026-07-15|HappyValley|1|3";

  const merged = mergeBetStateMaps(
    { [key]: { odds: 2, oddsConfirmed: false, updatedAt: 200 } },
    { [key]: { odds: null, oddsConfirmed: false, updatedAt: 100 } },
  );

  assert.equal(merged[key].odds, 2);
});


test("newer remote confirmed state wins record-by-record", () => {
  const { mergeBetStateMaps } = loadTemplateFunctions();
  const key = "bet|2026-07-15|HappyValley|1|3";

  const merged = mergeBetStateMaps(
    { [key]: { odds: 2, oddsConfirmed: false, updatedAt: 100 } },
    { [key]: { odds: 2, oddsConfirmed: true, updatedAt: 200 } },
  );

  assert.equal(merged[key].oddsConfirmed, true);
});


test("pending bet has no realised profit", () => {
  const { calcProfit } = loadTemplateFunctions();

  assert.equal(calcProfit({ confirmed: true, scratched: false, odds: 2, result: null }), null);
  assert.equal(calcProfit({ confirmed: true, scratched: false, odds: 2, result: 1 }), 1);
  assert.equal(calcProfit({ confirmed: true, scratched: false, odds: 2, result: 0 }), -1);
});


test("committed ROI result is not overwritten by stale pending local panel state", () => {
  const meeting = { date: "2026-07-15", venue: "HappyValley", region: "hkjc", analysts: ["Kelvin"] };
  const dashboardData = {
    meetings: [meeting],
    races: {
      "2026-07-15|HappyValley": {
        meeting,
        races_by_analyst: {
          Kelvin: [{
            race_number: 1,
            horses: [{ horse_number: 3, horse_name: "Test Horse" }],
          }],
        },
      },
    },
    consensus: {},
    roi: {
      bets: [{
        date: "2026-07-15",
        venue: "HappyValley",
        region: "hkjc",
        race_number: 1,
        horse_number: 3,
        horse_name: "Test Horse",
        stake: 1,
        odds: 2.5,
        result_position: 2,
        payout: 2.5,
        net_profit: 1.5,
        status: "won",
      }],
    },
  };
  const {
    getFilteredROI,
    setLocalStorageForTest,
    setRoiLedgerForTest,
  } = loadTemplateFunctions(dashboardData);
  const betKey = "bet|2026-07-15|HappyValley|1|3";
  setLocalStorageForTest("bets_2026-07-15_HappyValley", {
    [betKey]: {
      confirmed: true,
      scratched: false,
      odds: 2.5,
      result: null,
      updatedAt: 999,
    },
  });
  setRoiLedgerForTest([{
    ...dashboardData.roi.bets[0],
    _ledger_key: "2026-07-15|HappyValley|1|3",
  }]);

  const filtered = getFilteredROI();
  assert.equal(filtered.total_bets, 1);
  assert.equal(filtered.bets[0].status, "won");
  assert.equal(filtered.bets[0].result_position, 2);
  assert.equal(filtered.total_profit, 1.5);
});


test("ROI tombstone removes a matching pre-baked snapshot record", () => {
  const record = {
    date: "2026-07-15",
    venue: "HappyValley",
    region: "hkjc",
    race_number: 1,
    horse_number: 3,
    horse_name: "Test Horse",
    stake: 1,
    odds: 2.5,
    result_position: 2,
    payout: 2.5,
    net_profit: 1.5,
    status: "won",
  };
  const dashboardData = { meetings: [], races: {}, consensus: {}, roi: { bets: [record] } };
  const { getFilteredROI, setRoiLedgerForTest } = loadTemplateFunctions(dashboardData);
  setRoiLedgerForTest([{
    ...record,
    _ledger_key: "2026-07-15|HappyValley|1|3",
    _deleted: true,
  }]);

  const filtered = getFilteredROI();
  assert.equal(filtered.total_bets, 0);
});


test("pre-baked ROI records receive stable ledger keys for edit and delete actions", () => {
  const record = {
    date: "2026-07-15",
    venue: "HappyValley",
    region: "hkjc",
    race_number: 1,
    horse_number: 3,
    horse_name: "Snapshot Horse",
    stake: 1,
    odds: 2.5,
    result_position: null,
    payout: 0,
    net_profit: 0,
    status: "pending",
  };
  const dashboardData = { meetings: [], races: {}, consensus: {}, roi: { bets: [record] } };
  const { getFilteredROI } = loadTemplateFunctions(dashboardData);

  assert.equal(
    getFilteredROI().bets[0]._ledger_key,
    "2026-07-15|HappyValley|1|3",
  );
});


test("silk renderer is safe and only renders when a URL exists", () => {
  const { renderSilk } = loadTemplateFunctions();

  assert.equal(renderSilk({ horse_name: "No Silk" }), "");
  const html = renderSilk({
    horse_number: 1,
    horse_name: 'Test <Horse>',
    silk_url: 'https://racing.hkjc.com/racing/content/Images/RaceColor/K390.gif',
  }, "sm");
  assert.match(html, /horse-silk--sm/);
  assert.match(html, /K390\.gif/);
  assert.doesNotMatch(html, /Test <Horse>/);
});

test("HKJC horse profile link uses the official registration-year horse id", () => {
  const { hkjcHorseProfileUrl, renderHorseCard } = loadTemplateFunctions();
  assert.equal(
    hkjcHorseProfileUrl({ horse_code: "G292" }),
    "https://racing.hkjc.com/zh-hk/local/information/horse?horseid=HK_2021_G292",
  );
  assert.equal(
    hkjcHorseProfileUrl({ hkjc_horse_id: "HK_2024_K390", horse_code: "K390" }),
    "https://racing.hkjc.com/zh-hk/local/information/horse?horseid=HK_2024_K390",
  );
  assert.equal(
    hkjcHorseProfileUrl({ horse_code: "E114" }),
    "https://racing.hkjc.com/zh-hk/local/information/horse?horseid=HK_2020_E114",
  );
  assert.equal(
    hkjcHorseProfileUrl({
      horse_code: "J503",
      horse_profile_url: "https://racing.hkjc.com/zh-hk/local/information/horse?horseid=HK_2023_J503",
    }),
    "https://racing.hkjc.com/zh-hk/local/information/horse?horseid=HK_2023_J503",
  );
  assert.equal(hkjcHorseProfileUrl({ horse_name: "AU Runner" }), "");

  const hkHtml = renderHorseCard({ horse_number: 4, horse_name: "多利神駒", horse_code: "G292" });
  assert.match(hkHtml, /class="horse-card__official-link"/);
  assert.match(hkHtml, /horseid=HK_2021_G292/);
  assert.match(hkHtml, /target="_blank" rel="noopener noreferrer"/);
  assert.match(hkHtml, />官方馬匹資料 <span/);

  const matrixHtml = renderHorseCard({
    horse_number: 4,
    horse_name: "多利神駒",
    rating_matrix: { dimensions: [{ name: "段速表現", value: "✅", rationale: "優勢" }] },
  });
  assert.doesNotMatch(matrixHtml, /horse-card__section-title">📊 評級矩陣/);
  assert.doesNotMatch(matrixHtml, /✅ 段速表現/);

  const auHtml = renderHorseCard({ horse_number: 4, horse_name: "AU Runner" });
  assert.doesNotMatch(auHtml, /horse-card__official-link/);
});

test("both horse-card renderers keep the rating matrix out of the preview", () => {
  const reactSource = fs.readFileSync(
    new URL("../frontend/src/components/HorseCard.jsx", import.meta.url),
    "utf8",
  );
  const expandedStart = reactSource.indexOf("{expanded && hasAnalysis");
  const matrixRender = reactSource.indexOf("<RatingMatrixTable");

  assert.ok(expandedStart >= 0, "React horse card should have an expanded analysis boundary");
  assert.ok(matrixRender > expandedStart, "React rating matrix must only render after expansion");
});


test("HKJC silk reaches betting candidates and the ranked horse analysis", () => {
  const horse = {
    horse_number: 1,
    horse_name: "摘星聲升",
    horse_name_en: "EMERGING STAR",
    horse_code: "K390",
    silk_url: "https://racing.hkjc.com/racing/content/Images/RaceColor/K390.gif",
    jockey: "巴度",
    trainer: "蘇偉賢",
    final_grade: "A",
  };
  const meeting = { date: "2026-07-15", venue: "跑馬地", region: "hkjc", analysts: ["Kelvin", "Heison"] };
  const dashboardData = {
    meetings: [meeting],
    races: {
      "2026-07-15|跑馬地": {
        meeting,
        races_by_analyst: {
          Kelvin: [{ race_number: 1, horses: [horse], top_picks: [{ rank: 1, horse_number: 1, horse_name: horse.horse_name, grade: "A" }] }],
          Heison: [{ race_number: 1, horses: [horse], top_picks: [] }],
        },
      },
    },
    consensus: {
      "2026-07-15|跑馬地|1": {
        consensus: { consensus_horses: [{ horse_number: 1, horse_name: horse.horse_name, is_top2_consensus: true, kelvin_grade: "A", heison_grade: "A-" }] },
      },
    },
    roi: {},
  };
  const { getRaceBettingCandidates, renderSingleAnalystView, renderBetCard } = loadTemplateFunctions(dashboardData);

  const candidates = getRaceBettingCandidates(meeting, 1, true);
  assert.equal(candidates[0].silk_url, horse.silk_url);
  assert.equal(candidates[0].horse_name_en, "EMERGING STAR");
  const betCard = renderBetCard(candidates[0], meeting, 1);
  assert.match(betCard, /馬號/);
  assert.match(betCard, /EMERGING STAR/);
  assert.match(betCard, /bh-copy/);
  assert.match(betCard, /bh-meta-item/);
  assert.match(renderSingleAnalystView(dashboardData.races["2026-07-15|跑馬地"].races_by_analyst.Kelvin[0], "Kelvin"), /K390\.gif/);
  assert.match(renderSingleAnalystView(dashboardData.races["2026-07-15|跑馬地"].races_by_analyst.Kelvin[0], "Kelvin"), /EMERGING STAR/);
});

test("all races including newly arriving tail races stay open unless manually closed", () => {
  const context = loadTemplateFunctions();
  context.setCurrentViewForTest("test");
  for (let rn = 1; rn <= 9; rn++) assert.equal(context.isBetRaceExpanded(rn), true);
  context.toggleBetRace(8);
  assert.equal(context.isBetRaceExpanded("8"), false);
  assert.equal(context.isBetRaceExpanded(9), true);
  assert.equal(context.isBetRaceExpanded(10), true);
  context.toggleBetRace("8");
  assert.equal(context.isBetRaceExpanded(8), true);
});

test("mobile betting record keeps each bet readable as a compact card", () => {
  const { renderMobileRoiRecord, renderDesktopRoiHorse } = loadTemplateFunctions();
  const html = renderMobileRoiRecord({
    race: 1,
    num: 4,
    name: "多利神駒",
    name_en: "OUR LUCKY GLORY",
    silk_url: "https://racing.hkjc.com/racing/content/Images/RaceColor/K390.gif",
    jockey: "巴度",
    trainer: "蘇偉賢",
    grade: "B-",
    odds: 3,
    result: null,
    profit: null,
  });

  assert.match(html, /roi-mobile-item/);
  assert.match(html, /R1/);
  assert.match(html, /#4 · 多利神駒/);
  assert.match(html, /巴度/);
  assert.doesNotMatch(html, /蘇偉賢/);
  assert.match(html, /OUR LUCKY GLORY/);
  assert.match(html, /K390\.gif/);
  assert.match(html, /@3/);
  assert.match(html, /待賽果/);

  const desktop = renderDesktopRoiHorse({
    num: 4,
    name: "多利神駒",
    name_en: "OUR LUCKY GLORY",
    silk_url: "https://racing.hkjc.com/racing/content/Images/RaceColor/K390.gif",
  });
  assert.match(desktop, /OUR LUCKY GLORY/);
  assert.match(desktop, /K390\.gif/);
});

test("confirmed bet puts edit odds beside the odds heading", () => {
  const template = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  assert.match(template, /bh-step-heading/);
  assert.match(template, /bb-edit--inline/);
  assert.match(template, /bh-step-row bh-step-row--result/);
  assert.match(template, /\.bh-name-en \{[^}]*white-space: nowrap/);
  assert.match(template, /\.bh-grades \{[^}]*padding-left: 108px/);
});

test("multi-sport workspace shows provenance, archived-odds warnings, and add-to-bet actions", () => {
  const history = {
    nba: [{
      id: "nba-nyk-atl-brunson-25",
      event_date: "2026-04-24",
      event_name: "NYK @ ATL",
      market: "Player Points",
      selection: "Jalen Brunson 25+",
      odds: null,
      odds_status: "not_archived",
      outcome: "won",
      actual: "命中",
      metrics: { monte_carlo: 0.229, factor_model: 0.81 },
      insight: "兩個模型訊號衝突，實際命中。",
      provenance: "NBA Reflector observation log",
    }],
    tennis: [{
      id: "tennis-2026-07-23-halys-navone-aces",
      event_date: "2026-07-23",
      event_name: "Quentin Halys vs Mariano Navone",
      market: "Total Aces",
      selection: "Over 5.5",
      odds: 1.7,
      outcome: "won",
      actual: "9 aces",
      metrics: { model_probability: 0.7484, edge: 0.1531 },
      insight: "模型 value bet，賽後命中。",
      provenance: "tennis_wc.db + Tennis Daily Report",
    }],
  };
  const data = { ...EMPTY_DASHBOARD_DATA, sports_history: history };
  const { renderSportsWorkspace, setSportsTabForTest } = loadTemplateFunctions(data);
  setSportsTabForTest("archive");
  const nba = renderSportsWorkspace("nba");
  const tennis = renderSportsWorkspace("tennis");

  assert.match(nba, /NYK @ ATL/);
  assert.match(nba, /原始賠率未存檔/);
  assert.match(nba, /NBA Reflector observation log/);
  assert.doesNotMatch(nba, /onclick="openSportsBetModal/);
  assert.match(tennis, /Quentin Halys vs Mariano Navone/);
  assert.match(tennis, /1\.70/);
  assert.match(tennis, /模型概率 74\.8%/);
});

test("tennis cards show tier, tour, round and CLV context when available", () => {
  const data = {
    ...EMPTY_DASHBOARD_DATA,
    sports_history: {
      nba: [],
      tennis: [{
        id: "tennis-context",
        event_date: "2026-07-25",
        event_name: "A vs B",
        market: "Match Betting",
        selection: "A",
        odds: 2,
        category: "core_banker",
        outcome: "won",
        metrics: { clv: 0.04 },
        context: { tour: "ATP", round: "QF", tournament: "Sydney Open" },
      }],
    },
  };
  const { renderSportsWorkspace, setSportsTabForTest } = loadTemplateFunctions(data);
  setSportsTabForTest("roi");
  const html = renderSportsWorkspace("tennis");
  assert.match(html, /Tier CORE_BANKER/);
  assert.match(html, /ATP/);
  assert.match(html, /QF/);
  assert.match(html, /Sydney Open/);
  assert.match(html, /CLV \+4\.0%/);
});

test("sports ROI excludes pending bets and handles won lost and void results", () => {
  const { calculateSportsRoi } = loadTemplateFunctions();
  const roi = calculateSportsRoi([
    { sport: "tennis", stake: 2, status: "won", profit: 1.4, payout: 3.4 },
    { sport: "tennis", stake: 1, status: "lost", profit: -1, payout: 0 },
    { sport: "tennis", stake: 5, status: "pending", profit: 0, payout: 0 },
    { sport: "tennis", stake: 1, status: "void", profit: 0, payout: 1 },
  ]);

  assert.equal(roi.total_bets, 4);
  assert.equal(roi.settled_bets, 3);
  assert.equal(roi.total_stake, 4);
  assert.equal(roi.total_profit, 0.4);
  assert.equal(roi.roi_pct, 10);
});

test("multi-sport workspace has a single-column mobile contract", () => {
  const template = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  assert.match(template, /@media \(max-width: 840px\)[\s\S]*?\.history-grid \{ grid-template-columns:1fr; \}/);
  assert.match(template, /@media \(max-width: 840px\)[\s\S]*?\.sport-switch \{ flex:1;/);
  assert.match(template, /@media \(max-width: 520px\)[\s\S]*?\.sports-modal__grid \{ grid-template-columns:1fr; \}/);
});

test("sport URL state accepts HKJC AU NBA tennis and portfolio", () => {
  const { getInitialSportFromUrl, setLocationSearchForTest } = loadTemplateFunctions();
  setLocationSearchForTest("?sport=tennis");
  assert.equal(getInitialSportFromUrl(), "tennis");
  setLocationSearchForTest("?sport=nba");
  assert.equal(getInitialSportFromUrl(), "nba");
  setLocationSearchForTest("?sport=portfolio");
  assert.equal(getInitialSportFromUrl(), "portfolio");
  setLocationSearchForTest("?sport=au");
  assert.equal(getInitialSportFromUrl(), "au");
  // Old links (?sport=horses) and unknown values open the HKJC tab.
  setLocationSearchForTest("?sport=horses");
  assert.equal(getInitialSportFromUrl(), "hkjc");
  setLocationSearchForTest("?sport=football");
  assert.equal(getInitialSportFromUrl(), "hkjc");
});

test("HKJC and AU racing tabs each list only their own meetings", () => {
  const data = {
    ...EMPTY_DASHBOARD_DATA,
    meetings: [
      { date: "2026-10-11", venue: "ShaTin", region: "hkjc", analysts: ["Kelvin"] },
      { date: "2026-10-11", venue: "Randwick", region: "au", analysts: ["Kelvin"] },
      { date: "2026-10-07", venue: "HappyValley", region: "hkjc", analysts: ["Kelvin"] },
    ],
  };
  const { regionMeetings, setActiveRegionForTest, renderDashboard } = loadTemplateFunctions(data);
  assert.equal(JSON.stringify(regionMeetings("hkjc").map(m => m.venue)), '["ShaTin","HappyValley"]');
  assert.equal(JSON.stringify(regionMeetings("au").map(m => m.venue)), '["Randwick"]');
  setActiveRegionForTest("au");
  const html = renderDashboard();
  assert.match(html, /Randwick/);
  assert.doesNotMatch(html, /ShaTin|HappyValley/);
  // selectMeeting(i) indexes the full meetings array, so the AU card must keep index 1.
  assert.match(html, /selectMeeting\(1(, true)?\)/);
});

test("retrospective results stay in research history and separate costs from hit rates", () => {
  const { wcReports, wcFoldContent } = loadTemplateFunctions();
  const closed = wcReports();
  assert.match(closed, /歷史試算、假設同判決/);
  assert.doesNotMatch(closed, /13\.29%|−15\.31%/);
  const body = wcFoldContent("history");
  assert.match(body, /2026 年 12 月 20 日整理.*未入分.*唔計入實際回報/);
  assert.match(body, /1,613 場試算.*1\.830 降到 1\.816.*1\.759.*連贏未見改善/);
  assert.doesNotMatch(closed, /1,613 場試算/);
  assert.match(body, /347 場贏咗 142 場.*40\.4% 對 37\.2%.*未能證明有盈利/);
  assert.match(body, /2,422 場.*13\.29%.*15\.61%.*16\.43%.*未能計盈利/);
  assert.match(body, /前、中、後三段.*2\.97、1\.99、1\.98 個百分點.*未追過市場揀腳/);
  assert.match(body, /1,959 場.*−15\.31%/);
  assert.match(body, /352 個賽日.*36 日.*15 次.*−11\.53%.*−17\.19%.*187 日.*−6\.93%/);
  assert.match(body, /一膽四腳.*0\.80.*2\.50.*三重彩.*8\.05.*兩邊都蝕.*波動/);
  assert.match(body, /平分三注.*1,939 場.*−18\.43%.*−32\.17%.*1,918 場.*−17\.41%.*三季都蝕/);
  assert.match(body, /548 個馬次.*800 米、400 米.*16 種.*7 種.*誤差全部升咗/);
  assert.doesNotMatch(closed, /一膽四腳定首五全包|分差最大嗰場首選|畫面上三組都買|548 個馬次/);
  assert.match(body, /3,425 場估 28\.00%.*26\.83%.*2,980 場估 27\.15%.*26\.31%/);
  assert.match(body, /派三位.*57\.09%.*56\.73%.*派兩位.*31 場/);
  assert.match(body, /8,172 個馬次.*1,199 個.*核對/);
  assert.match(body, /Bonus 分飛.*逐注定整張扣本金/);
  assert.match(body, /模型六成、市場四成.*621 場換首選.*並列第一.*仍然落後純市場/);
  assert.equal((body.match(/<details class="wc-research-topic"/g) || []).length, 6);
  assert.doesNotMatch(closed, /雙膽互換|342 個賽日|沙田直路首選|351 日之中|原定 5%/);
  assert.equal((body.match(/<details class="wc-research-topic" open>/g) || []).length, 1);
  assert.doesNotMatch(closed, /621 場換首選/);
  assert.match(body, /175 組三T.*1,000.*2 次.*0 次/);
  assert.match(body, /782 組孖T.*44 組.*51 組.*波動/);
  assert.match(body, /同場同程 82 對.*1\.69.*1\.46.*未驗證.*命中率/);
  assert.doesNotMatch(closed, /同場同程 82 對|782 組孖T/);
  assert.match(body, /全程時間.*逐段速度.*7 日/);
  assert.match(body, /14 日、152 場、614 個馬次.*2 日較準.*誤差增加.*現役模型/);
  assert.doesNotMatch(body, /<button|\/study |data-command/);
  for (const key of ["gaps", "review", "forward", "calibration"]) {
    assert.doesNotMatch(wcFoldContent(key), /wc-findings/);
  }
});

test("portfolio workspace is backed by the D1 portfolio endpoint", () => {
  const template = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  assert.match(template, /id="sport-portfolio"[\s\S]*?showSport\('portfolio'\)/);
  assert.match(template, /const PORTFOLIO_ENDPOINT = [^;]*'\/api\/portfolio'/);
  assert.match(template, /function renderPortfolioWorkspace\(/);
});

test("portfolio periods: weeks run Monday to Sunday, months are calendar months", () => {
  const { pfPeriod } = loadTemplateFunctions();
  // 2026-11-07 is a Saturday.
  assert.equal(JSON.stringify(pfPeriod("week", "2026-11-07")), '{"start":"2026-11-02","end":"2026-11-08"}');
  assert.equal(JSON.stringify(pfPeriod("week", "2026-11-02")), '{"start":"2026-11-02","end":"2026-11-08"}');
  assert.equal(JSON.stringify(pfPeriod("week", "2026-11-08")), '{"start":"2026-11-02","end":"2026-11-08"}');
  assert.equal(JSON.stringify(pfPeriod("week", "2026-11-07", -1)), '{"start":"2026-10-26","end":"2026-11-01"}');
  assert.equal(JSON.stringify(pfPeriod("month", "2026-11-07")), '{"start":"2026-11-01","end":"2026-11-30"}');
  assert.equal(JSON.stringify(pfPeriod("month", "2026-03-15", -1)), '{"start":"2026-02-01","end":"2026-02-28"}');
  assert.equal(JSON.stringify(pfPeriod("month", "2026-01-10", -1)), '{"start":"2025-12-01","end":"2025-12-31"}');
  assert.equal(JSON.stringify(pfPeriod("day", "2026-11-01", -1)), '{"start":"2026-10-31","end":"2026-10-31"}');
});

test("portfolio shows all four sports: board for AU/NBA 大細/tennis, D1 for HKJC; NBA SGM left out", () => {
  const data = {
    ...EMPTY_DASHBOARD_DATA,
    roi_board: {
      status: "valid",
      domains: {
        au: { source: "au_betting", days: { "2026-11-02": { bets: 10, hits: 3, stake: 10, pnl: -2 }, "2026-10-31": { bets: 5, hits: 1, stake: 5, pnl: -3 } } },
        nba: { source: "tracking", days: { "2026-11-03": { bets: 2, hits: 2, stake: 2, pnl: 1.5 } } },
        tennis: { source: "精選", days: {}, cumulative: { bets: 0 } },
      },
    },
  };
  const t = loadTemplateFunctions(data);
  t.setPortfolioForTest({ days: { hkjc: { "2026-11-04": { bets: 4, hits: 1, stake: 4, pnl: 0.5 } } }, horses_by_region: { hkjc: { pending: 2 } } });
  t.setPfViewForTest("week");
  const html = t.renderPortfolioWorkspace();
  for (const label of ["香港賽馬", "AU 賽馬", "NBA 大細盤精選", "網球"]) assert.match(html, new RegExp(label));
  // NBA SGM is tracked on the NBA page only (Kelvin 2026-11-16): no card, not in the total.
  assert.doesNotMatch(html, /data-sport="nba"/);
  // Week of the latest settled day (Mon 11-02 .. Sun 11-08): AU 10 + HKJC 4, SGM's 2 excluded.
  assert.match(html, /11月2日 – 11月8日/);
  assert.match(html, /<span>注數<\/span><strong>14<\/strong>/);
  assert.match(html, /另有 2 注未結算唔計/);
  t.setPfViewForTest("all");
  assert.match(t.renderPortfolioWorkspace(), /<span>注數<\/span><strong>19<\/strong>/);
  assert.equal(t.pfSum(data.roi_board.domains.au.days, { start: "2026-11-01", end: "2026-11-30" }).pnl, -2);
  // 紙上對照：後端標 track_only 就照列但唔計入合計（Kelvin 2026-12-27）。
  data.roi_board.domains.au.track_only = true;
  const paper = loadTemplateFunctions(data);
  paper.setPortfolioForTest({ days: { hkjc: { "2026-11-04": { bets: 4, hits: 1, stake: 4, pnl: 0.5 } } } });
  paper.setPfViewForTest("all");
  const page = paper.renderPortfolioWorkspace();
  assert.match(page, /<span>注數<\/span><strong>4<\/strong>/);
  assert.match(page, /data-sport="au"/);
  assert.match(page, /唔計入合計/);
});

test("portfolio chart keeps AU end label short and tooltip label complete", () => {
  const data = { ...EMPTY_DASHBOARD_DATA, roi_board: { domains: {
    au: { label: "AU 賽馬（紙上對照）", days: {
      "2026-12-25": { bets: 1, pnl: -600 }, "2026-12-26": { bets: 1, pnl: -92.1634 },
    } },
  } } };
  const t = loadTemplateFunctions(data);
  const period = { start: "2026-12-25", end: "2026-12-26" };
  for (const [width, name] of [[375, "澳馬"], [1024, "AU 賽馬"]]) {
    t.setWidthForTest(width);
    const html = t.pfCumulativeChart(period);
    assert.match(html, new RegExp(`class="pf-endlabel">${name} −692\\.16u</text>`));
    assert.match(html, /AU 賽馬（紙上對照）/); // chart tooltip payload
    assert.equal(t.pfCumulativeChart(period), html);
  }
  assert.match(t.pfCumulativeChart({ start: "2026-12-26", end: "2026-12-26" }), /未夠兩日/);
});

test("sports ledger exposes per-leg settlement controls and D1 audit history", () => {
  const template = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  assert.match(template, /name="leg_status_\$\{index\}"/);
  assert.match(template, /組合注會按逐腿結果自動結算/);
  assert.match(template, /const AUDIT_ENDPOINT = [^;]*'\/api\/audit'/);
  assert.match(template, /function openBetAudit\(/);
  assert.match(template, />紀錄<\/button>/);
  assert.match(template, /Idempotency-Key/);
});

test("live tennis feed replaces fallback history and keeps combo legs in the bet draft", () => {
  const liveCombo = {
    id: "tennis:combo:live",
    sport: "tennis",
    category: "combo",
    event_date: "2026-07-25",
    // Not yet started: a pick whose match has begun is expired, whatever date it carries.
    start_time_utc: "2099-01-01T00:00:00Z",
    event_name: "2-match Combo · 價值膽",
    market: "Tennis Multi",
    selection: "Elina Avanesyan + Otto Virtanen",
    odds: 3.9,
    outcome: "pending",
    decision: "BET",
    bet_type: "combo",
    legs: [
      { selection: "Elina Avanesyan", odds: 2.5 },
      { selection: "Otto Virtanen", odds: 1.56 },
    ],
    metrics: {
      model_probability: 0.75,
      minimum_acceptable_odds: 3.4,
      confidence: 75,
    },
    risk: "逐腳結算",
    provenance: "tennis_wc.db · combo_tracker",
  };
  const data = {
    ...EMPTY_DASHBOARD_DATA,
    sports_history: { nba: [], tennis: [{ id: "fallback-old" }] },
    sports_feed: {
      schema_version: 2,
      sports: {
        nba: { validation_status: "unavailable", recommendations: [] },
        tennis: { validation_status: "valid", recommendations: [liveCombo] },
      },
    },
  };
  const { renderSportsWorkspace, sportsBetDraftFromSource, setSportsTabForTest } = loadTemplateFunctions(data);
  setSportsTabForTest("roi");
  const html = renderSportsWorkspace("tennis");
  const draft = sportsBetDraftFromSource(liveCombo, "tennis");

  assert.match(html, /今日建議/);
  assert.match(html, /2-match Combo/);
  assert.match(html, /最低可接受 3\.40/);
  assert.doesNotMatch(html, /fallback-old/);
  assert.equal(draft.bet_type, "combo");
  assert.equal(draft.legs.length, 2);
  assert.equal(draft.legs[1].selection, "Otto Virtanen");
});

test("pending recommendations always show a locked confirmation with extracted odds and editable stake", () => {
  const template = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  const { renderHistoryCard } = loadTemplateFunctions();
  const html = renderHistoryCard({
    id: "nba:2026-07-25:NYK_ATL:banker",
    sport: "nba",
    category: "banker",
    event_date: "2026-07-25",
    event_name: "NYK @ ATL",
    market: "Player Points",
    selection: "Jalen Brunson 25+",
    odds: 1.82,
    odds_status: "sportsbet_extracted",
    outcome: "pending",
    decision: "BET",
    bet_type: "single",
    metrics: { stake_units: 1.25 },
  }, "nba");

  assert.match(template, /function renderInlineBetDraft\(/);
  assert.match(template, /function enableInlineBetField\(/);
  assert.doesNotMatch(template, /function toggleInlineBetDraft\(/);
  assert.match(html, /Sportsbet 提取賠率/);
  assert.match(html, /name="actual_odds"[^>]*value="1\.82"[^>]*readonly/);
  assert.match(html, /name="stake"[^>]*value="1\.25"[^>]*readonly/);
  assert.match(html, /aria-label="修改實際賠率"/);
  assert.match(html, /aria-label="修改旺財建議注碼"/);
  assert.match(template, /旺財建議注碼/);
  assert.match(template, /確認落注/);
  assert.doesNotMatch(html, /＋ 加入投注單|收起投注確認/);
});

test("modals are native dialogs with a teardown that does not trust close events", () => {
  const html = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");

  // All three modals go through the one helper, as real <dialog> in the top layer.
  assert.match(html, /const dialog = document\.createElement\('dialog'\);/);
  assert.match(html, /if \(typeof dialog\.showModal === 'function'\) dialog\.showModal\(\);/);
  assert.match(html, /dialog\.roi-modal-dialog::backdrop/);
  assert.doesNotMatch(html, /roi-modal-backdrop/, "the hand-rolled overlay class must be gone");
  for (const id of ["sportsBetModal", "betAuditModal", "roi-edit-backdrop"]) {
    assert.ok(html.includes(`openModalDialog('${id}'`), `${id} must open via openModalDialog`);
  }

  // Measured: one engine's close() sets open=false but fires NEITHER cancel NOR close.
  // So teardown must be explicit, and Esc must be handled directly rather than left to
  // the native close request — otherwise the node leaks and the ROI editor keeps state.
  assert.match(html, /finishModalDialog\(dialog\);\s*\n\}/);
  assert.match(html, /if \(event\.key === 'Escape'\) \{\s*\n\s*event\.preventDefault\(\);\s*\n\s*closeModalDialog\(id\);/);
  // Idempotent, so an Esc-fired event plus an explicit close cannot run cleanup twice.
  assert.match(html, /if \(!dialog \|\| dialog\._wcFinished\) return;/);

  // The money-entry paths must be untouched by the conversion.
  assert.match(html, /onsubmit="saveSportsBet\(event,'\$\{esc\(record\.id\)\}',true\)"/);
  assert.match(html, /onsubmit="saveRoiRecord\(event\)"/);
});

test("off-screen analysis prose is skipped, but searchable text is not", () => {
  const html = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  assert.match(html, /\.analysis-document__section \{ content-visibility: auto; contain-intrinsic-size: auto 900px; \}/);
  // Safari does not expose content skipped this way to find-in-page, so it must never
  // be applied to what you would actually search for: horse names, ratings, jockeys.
  for (const selector of ["\\.horse-card", "\\.horse-card__name", "\\.data-readout", "\\.battlefield-ranking"]) {
    assert.doesNotMatch(
      html,
      new RegExp(`${selector} \\{[^}]*content-visibility`),
      `content-visibility must not be applied to ${selector} — it would hide it from find-in-page`,
    );
  }
});

test("view transitions animate real view changes only, never the bet-sync tick", () => {
  const html = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  // render() must gate on the PLACE changing (sport, view, race, sub-tab, meeting).
  // Without this the 15s /api/sync poll would animate the whole page while you
  // are reading a racecard. The place is built from navigation state only.
  assert.match(html, /const moved = wcLastPlace !== null && wcLastPlace\.key !== placeKey/);
  assert.match(html, /if \(!moved \|\| reduceMotion \|\| hidden\) \{ paint\(\); return; \}/);
  const place = html.slice(html.indexOf("function wcPlace()"), html.indexOf("const WC_HORSE_VIEW_ORDER"));
  assert.ok(place.length > 0);
  assert.doesNotMatch(place, /bet|sync|ledger|odds/i);
  // A backgrounded tab gets no frames; a transition there would hold the DOM back.
  assert.match(html, /document\.visibilityState !== 'visible'/);
  // Direction of travel follows the navigation, and is cleared afterwards.
  assert.match(html, /root\.dataset\.wcNav = direction/);
  for (const dir of ["left", "right", "forward", "back"]) {
    assert.ok(html.includes(`html[data-wc-nav="${dir}"]::view-transition-new(app-main)`), dir);
  }
  // #app-main's snapshot is painted above the root, so the header and the floating
  // tab bar need their own groups or the page slides over them and the navigation
  // vanishes on phones for the length of every transition.
  assert.match(html, /\.app-header \{ view-transition-name: wc-header; \}/);
  assert.match(html, /\.app-bottom-nav \{ view-transition-name: wc-tabbar; \}/);
  assert.doesNotMatch(html, /::view-transition-old\(root\) \{ display: none; \}/);
  // Sliding thumbs degrade to the original active style without JS.
  assert.match(html, /\.wc-seg > \.wc-seg-on \{ background: transparent !important;/);
  // Feature-detected and motion-respecting, with a plain render as the fallback path.
  assert.match(html, /matchMedia\('\(prefers-reduced-motion: reduce\)'\)\.matches/);
  assert.match(html, /function renderNow\(main\)/);
  // Only #app-main is named, so the header and tab bar do not animate.
  assert.match(html, /#app-main \{ view-transition-name: app-main; \}/);
  assert.match(html, /::view-transition-old\(app-main\)/);
});

test("the mobile race switcher sticks, and nothing upstream re-breaks it", () => {
  const html = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  const css = fs.readFileSync(new URL("../frontend/src/index.css", import.meta.url), "utf8");

  // Compact one-row scroller on mobile, sticky to the top.
  assert.match(html, /\.race-pills \{\s*position: sticky; top: 0;/);
  assert.match(html, /flex-wrap: nowrap; overflow-x: auto/);
  assert.match(html, /\.race-pill__name \{ display: none; \}/);
  // Active pill is brought into view — on R7 of 9 it starts off-screen right.
  assert.match(html, /race-pill--active'\);[\s\S]{0,160}scrollIntoView/);

  // Sticky dies silently if ANY ancestor is a scroll container. Both of these were
  // scroll containers before and both had to change; if either regresses, the sticky
  // bar stops sticking with no error anywhere.
  assert.match(css, /\.app-main \{[^}]*overflow-x: clip;/);
  assert.doesNotMatch(css, /\.app-main \{[^}]*overflow: hidden;/);
  assert.match(css, /html, body \{[^}]*overflow-y: visible;/);
  assert.doesNotMatch(css, /html, body \{[^}]*overflow-y: auto;/);
});

test("phones take the light page transition: no view-transition snapshot, no live blur on the tab bar", () => {
  const html = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  // Snapshotting a ~5,000px #app-main and freezing the old page until the new
  // one is built is what felt laggy on a phone (reported 2026-11-11).
  assert.match(html, /const lite = typeof matchMedia === 'function'\s+&& matchMedia\('\(max-width: 768px\), \(pointer: coarse\)'\)\.matches;/);
  assert.match(html, /if \(!lite && typeof document\.startViewTransition === 'function'\)/);
  assert.match(html, /if \(moved && !reduceMotion && !lite\) wcStagger\(main\)/);
  assert.match(html, /@media \(max-width: 768px\), \(pointer: coarse\) \{\s+#app-main\[data-wc-enter\] \{ animation: wc-lite-rise/);
  for (const name of ["wc-lite-rise", "wc-lite-left", "wc-lite-right"]) {
    assert.match(html, new RegExp(`@keyframes ${name} \\{ from \\{ opacity: 0; transform: translate3d\\(`), name);
  }
  const premium = html.slice(html.indexOf('<style id="wc-premium">'));
  const bar = premium.slice(premium.indexOf("/* ─── Mobile tab bar ─── */"), premium.indexOf("/* ─── View transitions ───"));
  assert.match(bar, /backdrop-filter: none;/);
  assert.doesNotMatch(bar, /blur\(/);
});

test("a valid feed that passed nothing falls back to history instead of blanking", () => {
  const historyCase = {
    id: "tennis-old", event_date: "2026-07-23", event_name: "Baez vs Hanfmann",
    market: "Sebastian Baez Aces", selection: "Over 1.5", odds: 1.88, outcome: "lost", metrics: {},
  };
  const data = {
    ...EMPTY_DASHBOARD_DATA,
    sports_history: { nba: [], tennis: [historyCase] },
    sports_feed: {
      sports: {
        // The exact shape that broke it: analysis ran fine, evidence gate passed nothing.
        tennis: { validation_status: "valid", recommendations: [], coverage: null, strategy: null },
      },
    },
  };
  const { sportsHistory, renderSportsHistory } = loadTemplateFunctions(data);

  assert.equal(sportsHistory("tennis").length, 1, "must fall back to history, not return the empty live list");
  const html = renderSportsHistory("tennis");
  // And it has to say today is a no-bet day, or the old case reads as today's pick.
  assert.match(html, /今日冇合格建議/);
  assert.match(html, /唔應該落注/);
  assert.match(html, /Baez vs Hanfmann/);
  // The no-bet answer comes before the diagnostics, not after them.
  assert.ok(html.indexOf("今日冇合格建議") < html.indexOf("history-grid"));
});

test("coverage and strategy diagnostics stay collapsed so picks are not buried", () => {
  const data = {
    ...EMPTY_DASHBOARD_DATA,
    sports_history: { nba: [], tennis: [{ id: "t", event_name: "M", metrics: {} }] },
    sports_feed: {
      sports: {
        tennis: {
          validation_status: "valid",
          recommendations: [],
          coverage: { fixtures_found: 10, sportsbet_priced_matches: 1, modelled_matches: 1, priced_ratio: 0.1 },
          strategy: { status: "RESEARCH_ONLY", enabled_families: [], families: { player_aces: { scorecard_settled: 3 } } },
        },
      },
    },
  };
  const { renderSportsHistory } = loadTemplateFunctions(data);
  const html = renderSportsHistory("tennis");
  // Both diagnostics still present — but inside one collapsed block, not stacked open.
  assert.match(html, /<details class="sports-diagnostics">/);
  assert.match(html, /資料覆蓋同策略狀態/);
  assert.match(html, /今日賽程 10 場/);
  assert.match(html, /RESEARCH_ONLY/);
  const iDetails = html.indexOf('class="sports-diagnostics"');
  assert.ok(html.indexOf("今日賽程 10 場") > iDetails, "coverage must sit inside the collapsed block");
  assert.ok(html.indexOf("RESEARCH_ONLY") > iDetails, "strategy must sit inside the collapsed block");
});

test("a feed with real recommendations still wins over history", () => {
  const live = {
    id: "tennis-live", event_date: "2026-07-31", start_time_utc: "2099-01-01T00:00:00Z",
    event_name: "Live Match",
    market: "Player Aces", selection: "Over 3.5", odds: 1.9, outcome: "pending", metrics: {},
  };
  const data = {
    ...EMPTY_DASHBOARD_DATA,
    sports_history: { nba: [], tennis: [{ id: "old", event_name: "Old Match", metrics: {} }] },
    sports_feed: { sports: { tennis: { validation_status: "valid", recommendations: [live] } } },
  };
  const { sportsHistory, renderSportsHistory } = loadTemplateFunctions(data);
  assert.equal(sportsHistory("tennis")[0].id, "tennis-live");
  const html = renderSportsHistory("tennis");
  assert.doesNotMatch(html, /今日冇合格建議/);
  assert.doesNotMatch(html, /Old Match/);
});

test("a snapshot whose picks have already started is not today's picks", () => {
  // 2026-10-20: the NBA tab offered 10-15 preseason combos, with a confirm button,
  // five days after they tipped off.  The CDN snapshot can be days old; the browser
  // has to judge expiry again on every render.
  const stale = {
    id: "nba:old", sport: "nba", event_date: "2000-01-01", event_name: "OLD @ GAME",
    market: "Same Game Multi", selection: "stale combo", odds: 3.4, outcome: "pending",
    decision: "BET", bet_type: "combo", legs: [], metrics: {},
  };
  const data = {
    ...EMPTY_DASHBOARD_DATA,
    sports_history: { nba: [{ id: "archive", event_name: "Archive Case", metrics: {} }], tennis: [] },
    sports_feed: { sports: { nba: {
      validation_status: "valid", analysis_run_id: "nba:2000-01-01", recommendations: [stale],
    } } },
  };
  const { hasLiveSportsFeed, sportsFeedExpired, renderSportsHistory } = loadTemplateFunctions(data);
  assert.equal(hasLiveSportsFeed("nba"), false);
  assert.equal(sportsFeedExpired("nba"), true);
  const html = renderSportsHistory("nba");
  assert.match(html, /已經開賽／過期/);
  assert.doesNotMatch(html, /stale combo/);
  assert.doesNotMatch(html, /今日冇合格建議/);
});

test("on the same day a started NBA game drops out of today's picks and an unstarted one stays", () => {
  // 2026-10-21: BOS@DET tipped 06:00 and still offered 確認落注 at noon, because the page
  // only compared dates.  start_time_utc is judged against the clock on every render.
  const pick = (id, start) => ({
    id, sport: "nba", event_date: sydneyDateForTest(), event_name: id, market: "Same Game Multi",
    selection: id, odds: 3.4, outcome: "pending", decision: "BET", bet_type: "combo",
    legs: [], metrics: {}, start_time_utc: start,
  });
  const started = pick("started", "2000-01-01T00:00:00Z");
  const upcoming = pick("upcoming", "2099-01-01T00:00:00Z");
  const data = {
    ...EMPTY_DASHBOARD_DATA,
    sports_feed: { sports: { nba: {
      validation_status: "valid", analysis_run_id: "nba:" + sydneyDateForTest(),
      recommendations: [started, upcoming],
    } } },
  };
  const { sportsHistory } = loadTemplateFunctions(data);
  assert.deepEqual([...sportsHistory("nba").map((item) => item.id)], ["upcoming"]);
});

function sydneyDateForTest() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Australia/Sydney" }).format(new Date());
}

test("live NBA picks carry the calibration notice and flag only legs at 70%+", () => {
  const combo = {
    id: "nba:cal", sport: "nba", event_date: "2099-01-01", start_time_utc: "2099-01-01T00:00:00Z",
    event_name: "AAA @ BBB", market: "Same Game Multi", selection: "combo", odds: 3.4, outcome: "pending",
    decision: "BET", bet_type: "combo", metrics: {},
    legs: [
      { selection: "High P (AAA) PTS 10+", market: "Player PTS", odds: 1.3, metrics: { model_probability: 0.77 } },
      { selection: "Low P (BBB) REB 6+", market: "Player REB", odds: 1.8, metrics: { model_probability: 0.60 } },
      { selection: "No P (BBB) AST 4+", market: "Player AST", odds: 1.5 },
    ],
  };
  const data = { ...EMPTY_DASHBOARD_DATA, sports_feed: { sports: { nba: {
    validation_status: "valid", analysis_run_id: "nba:2099-01-01", recommendations: [combo] } } } };
  const { renderSportsHistory } = loadTemplateFunctions(data);
  const html = renderSportsHistory("nba");
  assert.match(html, /校準提示（離線量度，唔係利潤結論）/);
  assert.match(html, /EXP-20261021-05／06/);
  assert.equal((html.match(/pick-leg__calib/g) || []).length - (html.match(/\.pick-leg__calib/g) || []).length, 1);
  assert.match(html, /High P \(AAA\) PTS 10\+<em class="pick-leg__calib"/);
  assert.doesNotMatch(html, /Low P \(BBB\) REB 6\+<em/);
});

test("the calibration notice is NBA-only and never shown on history or tennis", () => {
  const history = { ...EMPTY_DASHBOARD_DATA, sports_history: { nba: [{ id: "h", event_name: "Old", metrics: { model_probability: 0.9 } }], tennis: [] } };
  const nbaHistory = loadTemplateFunctions(history).renderSportsHistory("nba");
  assert.doesNotMatch(nbaHistory, /校準提示/);
  const tennisLive = { ...EMPTY_DASHBOARD_DATA, sports_feed: { sports: { tennis: {
    validation_status: "valid", analysis_run_id: "tennis:2099-01-01",
    recommendations: [{ id: "t", sport: "tennis", event_date: "2099-01-01", start_time_utc: "2099-01-01T00:00:00Z",
      event_name: "A vs B", market: "Match Winner", selection: "A", odds: 1.8, outcome: "pending",
      decision: "BET", bet_type: "single", legs: [], metrics: { model_probability: 0.9 } }] } } } };
  const tennisHtml = loadTemplateFunctions(tennisLive).renderSportsHistory("tennis");
  assert.doesNotMatch(tennisHtml, /校準提示/);
  assert.doesNotMatch(tennisHtml, /pick-leg__calib"/);
});

test("an exporter-expired NBA snapshot says the analysis is not out yet", () => {
  const data = {
    ...EMPTY_DASHBOARD_DATA,
    sports_feed: { sports: { nba: {
      validation_status: "expired", analysis_run_id: "nba:2026-10-15", recommendations: [],
    } } },
  };
  const { sportsFeedExpired } = loadTemplateFunctions(data);
  assert.equal(sportsFeedExpired("nba"), true);
});

test("a firewall-blocked NBA day shows a blocked notice instead of picks", () => {
  const data = {
    ...EMPTY_DASHBOARD_DATA,
    sports_history: { nba: [{ id: "archive", event_name: "Archive Case", metrics: {} }], tennis: [] },
    sports_feed: { sports: { nba: {
      validation_status: "blocked", analysis_run_id: "nba:2026-10-21",
      warnings: ["nba_firewall_blocked:BOS_DET"], recommendations: [],
    } } },
  };
  const { renderSportsHistory } = loadTemplateFunctions(data);
  const html = renderSportsHistory("nba");
  assert.match(html, /今日 NBA 分析未通過發佈檢查/);
  assert.match(html, /2026-10-21/);
  assert.doesNotMatch(html, /今日冇合格建議/);
});

test("tennis reference picks render as reference, never as a bet to place", () => {
  const reference = {
    id: "tennis:reference:1", sport: "tennis", category: "reference_model_edge",
    event_date: "2099-01-01", start_time_utc: "2099-01-01T00:00:00Z",
    event_name: "A vs B", market: "Match Winner", selection: "A", odds: 2.4,
    outcome: "pending", decision: "BET", bet_type: "single", legs: [], metrics: {},
  };
  const started = { ...reference, id: "tennis:reference:2", start_time_utc: "2000-01-01T00:00:00Z" };
  const data = {
    ...EMPTY_DASHBOARD_DATA,
    sports_feed: { sports: { tennis: {
      validation_status: "valid", recommendations: [], reference_picks: [reference, started],
    } } },
  };
  const { sportsReferencePicks, renderSportsHistory } = loadTemplateFunctions(data);
  assert.deepEqual([...sportsReferencePicks("tennis").map((item) => item.id)], ["tennis:reference:1"]);
  const html = renderSportsHistory("tennis");
  assert.match(html, /參考：模型 edge 單（1 個，唔係正式建議）/);
  assert.match(html, /未過正式落注閘/);
  assert.doesNotMatch(html, /tennis:reference:2/);
});

test("a bare over/under line is joined to its subject, a self-describing pick is not", () => {
  const { sportsPickLines } = loadTemplateFunctions();
  // Spread the vm-realm result into this realm: deepStrictEqual compares prototypes,
  // and objects built inside the vm carry a different Object.prototype.
  const lines = (item) => ({ ...sportsPickLines(item) });
  // Tennis puts the subject in market and the side in selection — "Over 1.5" alone
  // tells you nothing about what to back.
  assert.deepEqual(
    lines({ market: "Sebastian Baez Aces", selection: "Over 1.5" }),
    { kicker: "", headline: "Sebastian Baez Aces · Over 1.5" },
  );
  for (const bare of ["Under 5.5", "O2.5", "u 1.5"]) {
    assert.match(sportsPickLines({ market: "Total Games", selection: bare }).headline, /^Total Games · /);
  }
  // NBA selections already name the player and the line; market is a category.
  assert.deepEqual(
    lines({ market: "Player Points", selection: "Jalen Brunson 25+" }),
    { kicker: "Player Points", headline: "Jalen Brunson 25+" },
  );
  assert.equal(sportsPickLines({ market: "", selection: "Solo pick" }).headline, "Solo pick");
  assert.equal(sportsPickLines({ market: "Only market", selection: "" }).headline, "Only market");
  assert.equal(sportsPickLines({}).headline, "—");
});

test("combo legs are parsed out of both object and pre-formatted string form", () => {
  const { sportsLegParts } = loadTemplateFunctions();
  const parts = (leg) => ({ ...sportsLegParts(leg) });
  assert.deepEqual(
    parts("Sebastian Baez aces Over 1.5 @ 1.88 · LOST"),
    { label: "Sebastian Baez aces Over 1.5", odds: 1.88, status: "lost" },
  );
  assert.deepEqual(
    parts({ event_name: "A vs B", market: "aces", selection: "Over 5.5", odds: 1.95, status: "won" }),
    { label: "A vs B · aces · Over 5.5", odds: 1.95, status: "won" },
  );
  // No price and no status must not corrupt the label.
  assert.deepEqual(parts("Plain leg"), { label: "Plain leg", odds: null, status: null });
  assert.equal(sportsLegParts({}).label, "未命名 leg");
});

test("a combo shows every leg with its own price, not just the combined odds", () => {
  const { renderHistoryCard } = loadTemplateFunctions();
  const html = renderHistoryCard({
    id: "tennis-combo", event_date: "2026-07-23", event_name: "3-match Prop Combo",
    market: "Aces Combo", selection: "Baez O1.5 + Buse O5.5 + Halys O5.5",
    bet_type: "combo", odds: 6.23, outcome: "lost", metrics: {},
    legs: [
      "Sebastian Baez aces Over 1.5 @ 1.88 · LOST",
      "Buse/Etcheverry total aces Over 5.5 @ 1.95 · WON",
      "Halys/Navone total aces Over 5.5 @ 1.70 · WON",
    ],
  }, "tennis");

  assert.match(html, /3 腳 combo/);
  assert.equal((html.match(/class="pick-leg\b/g) || []).length, 3, "one row per leg");
  for (const price of ["1.88", "1.95", "1.70"]) assert.ok(html.includes(price), `leg price ${price} must show`);
  assert.match(html, /合併賠率[\s\S]*6\.23/);
  // Per-leg results, so a 2/3 combo reads as a loss for an identifiable reason.
  assert.match(html, /pick-leg--lost/);
  assert.match(html, /pick-leg--won/);
});

test("a review-only observation is never presented as something to bet", () => {
  const { renderHistoryCard } = loadTemplateFunctions();
  const html = renderHistoryCard({
    id: "nba-obs", event_date: "2026-04-24", event_name: "CLE @ TOR",
    market: "Bench Player Props", selection: "Bench minutes assumption",
    odds: null, outcome: "review", metrics: {},
  }, "nba");

  assert.match(html, /觀察筆記/);
  assert.match(html, /唔係投注建議/);
  assert.match(html, /pick-block--note/);
  // The 落注 label must be absent — that word is what tells the user to back it.
  assert.doesNotMatch(html, /🎯 落注/);
});

test("cards lead with the fixture and fold model commentary away", () => {
  const { renderHistoryCard } = loadTemplateFunctions();
  const html = renderHistoryCard({
    id: "t1", event_date: "2026-07-23", event_name: "Baez vs Hanfmann",
    market: "Sebastian Baez Aces", selection: "Over 1.5", odds: 1.88,
    outcome: "lost", metrics: {}, insight: "why", risk: "risk", actual: "0 aces",
  }, "tennis");

  // Fixture, then the pick, then the collapsed prose — in that document order.
  const iFixture = html.indexOf("history-card__event");
  const iPick = html.indexOf("pick-block__headline");
  const iMore = html.indexOf("history-card__more");
  assert.ok(iFixture < iPick && iPick < iMore, "fixture → pick → details");
  assert.match(html, /<details class="history-card__more">/);
  assert.match(html, /Sebastian Baez Aces · Over 1\.5/);
  assert.match(html, /賠率 <strong>1\.88<\/strong>/);
  // Prose is present but inside the collapsed block.
  assert.ok(html.indexOf("why") > iMore);
  assert.ok(html.indexOf("risk") > iMore);
});

test("settled historical examples cannot be added as new bets", () => {
  const { renderHistoryCard } = loadTemplateFunctions();
  const html = renderHistoryCard({
    id: "nba-old-case",
    sport: "nba",
    event_date: "2026-04-24",
    event_name: "NYK @ ATL",
    market: "Player Points",
    selection: "Jalen Brunson 25+",
    odds: null,
    outcome: "won",
    decision: "BET",
    metrics: {},
  }, "nba");

  assert.match(html, /舊案例只供檢討/);
  assert.doesNotMatch(html, /inline-bet-confirm|確認落注/);
});

test("saved bet cards update the result inline without editing event metadata", () => {
  const template = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");

  assert.match(template, /function updateSportsBetResult\(/);
  assert.match(template, /function updateSportsComboLegResult\(/);
  assert.match(template, /onchange="updateSportsBetResult\(/);
  assert.match(template, /onchange="updateSportsComboLegResult\(/);
  assert.match(template, /function openSportsOddsEditor\(/);
  assert.match(template, /實際賠率/);
  assert.doesNotMatch(template, /openSportsBetModal\(null,'\$\{esc\(record\.id\)\}'\)/);
});

test("ROI explains that new analysis replaces recommendations but never confirmed ledger records", () => {
  const data = {
    ...EMPTY_DASHBOARD_DATA,
    sports_history: { nba: [], tennis: [] },
    sports_feed: {
      schema_version: 2,
      sports: {
        nba: {
          analysis_run_id: "nba:2026-07-25",
          validation_status: "valid",
          recommendations: [{
            id: "nba-live",
            sport: "nba",
            event_date: "2026-07-25",
            event_name: "NYK @ ATL",
            market: "Player Points",
            selection: "Jalen Brunson 25+",
            odds: 1.82,
            outcome: "pending",
            decision: "BET",
            metrics: {},
          }],
        },
        tennis: { validation_status: "unavailable", recommendations: [] },
      },
    },
  };
  const { renderSportsWorkspace, setSportsTabForTest } = loadTemplateFunctions(data);
  setSportsTabForTest("bets");
  // 2026-11-13: NBA has no 實際投注 tab; the shared ROI page still serves tennis.
  const html = renderSportsWorkspace("tennis");

  assert.match(html, /新分析只會替換「今日建議」/);
  assert.match(html, /已確認投注同 ROI 永久保留/);
});

test("tennis workspace shows fixture, Sportsbet and model coverage timestamps", () => {
  const data = {
    ...EMPTY_DASHBOARD_DATA,
    sports_history: { nba: [], tennis: [] },
    sports_feed: {
      schema_version: 2,
      sports: {
        nba: { validation_status: "unavailable", recommendations: [] },
        tennis: {
          analysis_run_id: "tennis:2026-07-29",
          validation_status: "valid",
          recommendations: [],
          strategy: {
            status: "RESEARCH_ONLY",
            raw_scorecard_settled: 15,
            enabled_families: [],
            families: {
              player_aces: { scorecard_settled: 15 },
              player_total_games: { scorecard_settled: 0 },
              player_exact_set_score: { scorecard_settled: 8 },
            },
          },
          coverage: {
            fixtures_found: 102,
            sportsbet_priced_matches: 58,
            singles_candidates: 54,
            modelled_matches: 54,
            unmodelled_priced_matches: 4,
            priced_ratio: 0.5686,
            latest_sportsbet_scrape: "2026-07-29T03:43:50Z",
            latest_analysis: "2026-07-29T03:46:10Z",
          },
        },
      },
    },
  };
  const { renderSportsWorkspace, setSportsTabForTest } = loadTemplateFunctions(data);
  setSportsTabForTest("roi");
  const html = renderSportsWorkspace("tennis");

  assert.match(html, /今日賽程 102 場/);
  assert.match(html, /Sportsbet 已開盤 58 場/);
  assert.match(html, /可建模單打 54 場/);
  assert.match(html, /已建模 54 場/);
  assert.match(html, /未入模型 4 場/);
  assert.match(html, /覆蓋 56\.9%/);
  assert.match(html, /最後 Sportsbet 抓取：2026-07-29T03:43:50Z/);
  assert.match(html, /Prop 策略：RESEARCH_ONLY/);
  assert.match(html, /Player Aces 15\/120/);
  assert.match(html, /Player Exact Set Score 8\/120/);
  assert.match(html, /分析已完成，但未有通過模型及風控門檻/);
});


// ── 形勢推演：預測起步位圖 ────────────────────────────────────────────────
// 2026-09-02：`parseBattlefieldOverview` 會將**每一個** markdown 表由 notes 度
// 剷走，只留返「項目/內容」同「排名/馬號」兩個佢認得嘅。所以新加嘅預測起步位表
// 如果冇喺呢度認住，喺 dashboard 就會完全消失（表被剷、又冇人畫返出嚟）。
const SPEEDMAP_OVERVIEW = `## [第一部分] 🗺️ 戰場全景

| 項目 | 內容 |
|:---|:---|
| 賽事格局 | Race 3 / 1200m / TEST |
| 出馬數 | 8 |

**🏃 形勢推演**

| 預測定位 | 馬號 | 馬名 | 我哋 | 官方 | 混合 |
|---:|---:|---|---:|---:|---:|
| 1 | 4 | African Daisy | 1.8 | 1 | 1 |
| 2 | 2 | Regimental Colours | 4.5 | 4 | 2 |
| 3 | 7 | Catahoula | 6.8 | 2 | 3 |

> 「我哋」= 近仗起步位加權平均（越細 = 越前）；「官方」= Sportsbet Speedmap 預測定位序；「混合」= 30% 官方 + 70% 我哋（場內 z-score）。
- 前置馬唔多，邊匹願意主動搶位會直接影響前中段落位。

**📊 全場綜合戰力排名**

| 排名 | 馬號 | 馬名 | 綜合戰力分 | Grade |
|---:|---:|---|---:|---|
| 1 | 4 | African Daisy | 79.9 | A- |
`;

test("預測起步位表唔會靜靜消失", () => {
  const api = loadTemplateFunctions();
  const overview = api.parseBattlefieldOverview(SPEEDMAP_OVERVIEW);
  assert.ok(overview.speedmap, "要認得預測定位表");
  // vm context 出嚟嘅 Array 唔同 realm，deepEqual 會因為 prototype 唔同而失敗
  assert.equal(JSON.stringify(overview.speedmap.headers),
               JSON.stringify(["預測定位", "馬號", "馬名", "我哋", "官方", "混合"]));
  assert.equal(overview.speedmap.rows.length, 3);
  // 認得之後表就要由 notes 剷走，唔可以又出圖又出表
  assert.ok(!/\|\s*預測定位/.test(overview.notes));
  // 2026-09-02: 四句固定樣板（未納入步速預測 / 前置馬唔多 / 留後馬若入直路 /
  // 「資料」=…）應 Kelvin 要求剷走。第一句尤其唔可以留 —— 佢寫住「未納入步速
  // 預測」，而個圖就喺佢上面，兩者互相矛盾。
  assert.doesNotMatch(overview.notes, /前置馬唔多|未納入步速預測|留後馬若入直路|評分建基於幾多真數據/);
});

test("預測起步位畫成圖，而且標返兩個來源嘅分歧", () => {
  const api = loadTemplateFunctions();
  const overview = api.parseBattlefieldOverview(SPEEDMAP_OVERVIEW);
  const svg = api.speedMapSvgFromTable(overview.speedmap);
  assert.match(svg, /speedmap-forecast/);
  assert.match(svg, /African Daisy/);
  assert.match(svg, /官方 Speedmap/);
  // Catahoula 我哋 6.8 / 官方 2 —— 分歧 4.8，一定要標出嚟
  assert.match(svg, /分歧 4\.8/);
});

test("battlefield 整體出到個圖", () => {
  const api = loadTemplateFunctions();
  const html = api.renderBattlefieldOverview(SPEEDMAP_OVERVIEW, []);
  assert.match(html, /speedmap-forecast/);
  assert.match(html, /African Daisy/);
  // 圖例已經講咗「混合 = 30% 官方」，唔好再喺 notes 出多次同一句
  assert.equal((html.match(/近仗起步位加權平均/g) || []).length, 0);
});

test("冇預測起步位表嘅舊報告照樣行", () => {
  const api = loadTemplateFunctions();
  const overview = api.parseBattlefieldOverview(`## [第一部分] 🗺️ 戰場全景

| 項目 | 內容 |
|:---|:---|
| 出馬數 | 8 |

- 形勢推演暫時以跑法分佈為主。
`);
  assert.equal(overview.speedmap, null);
  assert.equal(api.speedMapSvgFromTable(overview.speedmap || { headers: [], rows: [] }), "");
});


// ── 賽道幾何條 ────────────────────────────────────────────────────────────
// 數據由 payload 嚟（`meeting.track_geometry`），唔係由報告文字 parse ——
// 所以舊報告唔使重新渲染都有。96 個場地得 85 個有數，另外 11 個要留白唔好出空格。
test("賽道幾何有數就顯示", () => {
  const api = loadTemplateFunctions();
  const html = api.renderTrackGeometry({
    circumference_m: 2087, straight_m: 491, direction: "anticlockwise",
    classification: "Metropolitan", surface: "Turf",
  });
  assert.match(html, /2087m/);
  assert.match(html, /491m/);
  assert.match(html, /逆時針/);
  assert.match(html, /Metropolitan/);
});

test("賽道幾何冇數就唔出格，唔好出空欄", () => {
  const api = loadTemplateFunctions();
  assert.equal(api.renderTrackGeometry(null), "");
  assert.equal(api.renderTrackGeometry({}), "");
  // Broome 呢類：兩個來源加人手都查唔到
  assert.equal(api.renderTrackGeometry({ circumference_m: 0, straight_m: 0 }), "");
});

test("只有周長冇直路都出得（Hawkesbury 呢類）", () => {
  const api = loadTemplateFunctions();
  const html = api.renderTrackGeometry({ circumference_m: 2070, straight_m: 0, direction: "clockwise" });
  assert.match(html, /2070m/);
  assert.match(html, /順時針/);
  assert.ok(!/直路/.test(html), "冇直路數據就唔應該出「直路」");
});

test("battlefield 會將賽道幾何畫埋入去", () => {
  const api = loadTemplateFunctions();
  const html = api.renderBattlefieldOverview(SPEEDMAP_OVERVIEW, [],
    { circumference_m: 1805, straight_m: 173, direction: "anticlockwise" });
  assert.match(html, /1805m/);
  assert.match(html, /173m/);
  // 冇傳幾何嘅時候唔可以爆
  assert.doesNotThrow(() => api.renderBattlefieldOverview(SPEEDMAP_OVERVIEW, []));
});


test("trackwork timeline lists gallops and trials with times and the 從化 stay", () => {
  const { renderTrackworkTimeline } = loadTemplateFunctions();
  const html = renderTrackworkTimeline({ trackwork_timeline: {
    window_days: 21, gallops: 3, trials: 1, trotting: 18, swimming: 18, gallop_trend: "放緩",
    race_jockey_involved: true, readiness: 95,
    conghua_stay: { from: "2026-09-20", to: "2026-10-08", days: 19 },
    work: [{ date: "2026-09-28", type: "試閘", location: "從化 草地", time: 56.9, sectionals: [21.3, 22.3], rider: "潘明輝", gear: "" }],
  }});
  assert.match(html, /晨操時間線/);
  assert.match(html, /從化 2026-09-20 → 2026-10-08（19 日/);
  assert.match(html, /試閘<\/td><td>從化 草地<\/td><td>56\.9<\/td><td>21\.3 \/ 22\.3/);
  assert.equal(renderTrackworkTimeline({}), "");
});


test("bet summary floats only with confirmed bets and separates pending from settled", () => {
  const meeting = { date: "2026-10-14", venue: "HappyValley", region: "hkjc", analysts: ["Kelvin"] };
  const horses = [1, 2].map(n => ({horse_number:n, horse_name:`Horse ${n}`, final_grade:"A"}));
  const data = { meetings:[meeting], races:{"2026-10-14|HappyValley":{meeting, races_by_analyst:{Kelvin:[{
    race_number:9, horses, top_picks:horses.map((h,i)=>({...h,rank:i+1,grade:"A"})),
  }]}}}, consensus:{}, roi:{} };
  const context = loadTemplateFunctions(data);
  context.setSelectedMeetingForTest(meeting);
  let html = context.renderDashboard();
  assert.match(html, /已確認 0 注/);
  assert.doesNotMatch(html, /class="bp-bar bp-bar--fixed"/);
  const state = {
    "bet|2026-10-14|HappyValley|9|1":{confirmed:true,odds:2,result:1},
    "bet|2026-10-14|HappyValley|9|2":{confirmed:true,odds:3,result:null},
  };
  context.setLocalStorageForTest("bets_2026-10-14_HappyValley", state);
  context.loadBettingState();
  html = context.renderDashboard();
  assert.match(html, /class="bp-bar bp-bar--fixed"/);
  assert.match(html, /已確認 2 注/);
  assert.match(html, /1 注待賽果/);
  assert.match(html, /\+\$1\.00/);
  state["bet|2026-10-14|HappyValley|9|2"].scratched = true;
  context.setLocalStorageForTest("bets_2026-10-14_HappyValley", state);
  context.loadBettingState();
  html = context.renderDashboard();
  assert.match(html, /已確認 1 注/);
  assert.match(html, /全部已結算/);
});



test('blended AU chances never claim result calibration and never guess a place chance', () => {
  const {renderRunnerChances, renderModelProbChip} = loadTemplateFunctions();
  const horse = (n, basis) => ({horse_number: n, horse_name: `H${n}`, rank: n, model_probability: {win: .5, top3: basis ? null : .8,
    place: basis ? null : .7, places_paid: 3, field_n: 8, fit_until: '2026-12-25', n_days: 30, n_races: 900, ...(basis ? {basis} : {})}});
  const mixed = [1, 2].map(n => horse(n, 'frozen_weights')), old = [1, 2].map(n => horse(n));
  assert.match(renderRunnerChances(mixed), /未有賽果校準/);
  assert.match(renderModelProbChip(mixed[0]), /入位 <b>—<\/b>/);
  assert.doesNotMatch(renderModelProbChip(mixed[0]), /場賽果校準/);
  assert.match(renderRunnerChances(old), /列出，用過往賽果校準。未計今場賠率。/);
});

test("region switches load that meeting's confirmed bets", () => {
  const hk = {date:"2026-10-14",venue:"HappyValley",region:"hkjc",analysts:["Kelvin"]};
  const au = {date:"2026-10-14",venue:"Ascot",region:"au",analysts:["Kelvin"]};
  const race = {race_number:1,horses:[{horse_number:1,horse_name:"Test",final_grade:"A"}],top_picks:[{horse_number:1,horse_name:"Test",grade:"A",rank:1}]};
  const context = loadTemplateFunctions({meetings:[hk,au],races:{
    "2026-10-14|HappyValley":{meeting:hk,races_by_analyst:{Kelvin:[race]}},
    "2026-10-14|Ascot":{meeting:au,races_by_analyst:{Kelvin:[race]}},
  },consensus:{},roi:{}});
  context.setLocalStorageForTest("bets_2026-10-14_HappyValley",{
    "bet|2026-10-14|HappyValley|1|1":{confirmed:true,odds:2,result:null},
  });
  context.showSport("hkjc");
  assert.match(context.renderDashboard(), /已確認 1 注/);
  context.showSport("au");
  assert.match(context.renderDashboard(), /已確認 0 注/);
  context.showSport("hkjc");
  assert.match(context.renderDashboard(), /已確認 1 注/);
});


test("AU full-time banner distinguishes published legacy and captured new predictions", () => {
  const { renderAuFullTimeStatus } = loadTemplateFunctions();
  const legacy = renderAuFullTimeStatus({});
  assert.match(legacy, /2026-10-16/);
  assert.match(legacy, /發布時模型/);
  const current = renderAuFullTimeStatus({ full_time_speed: { status: "ready", covered: 4, field_size: 10 }});
  assert.match(current, /4\/10/);
  assert.match(current, /缺資料嘅馬今項維持中性/);
  assert.doesNotMatch(current, /發布時模型/);
});


test("horse card shows captured full-time index and actual contribution, not an invented speed score", () => {
  const { renderHorseCard } = loadTemplateFunctions();
  const horse = { horse_number: 1, horse_name: "Time Horse", full_time_speed: {
    status: "observed", context_index: 101.25, latest_kmh: 61.23, contribution: -0.4,
  }};
  const current = renderHorseCard(horse);
  assert.match(current, /101\.25/);
  assert.match(current, /61\.23 km\/h/);
  assert.match(current, /-0\.40 分/);
  const missing = renderHorseCard({ ...horse, full_time_speed: { status: "no_matched_formal_runs" }});
  assert.match(missing, /今項中性 0 分/);
  assert.doesNotMatch(renderHorseCard({ horse_number: 1, horse_name: "Legacy" }), /全程情境指數/);
});


test("speed signal scores stay separate from signed seconds in the value", () => {
  const { renderSubScoreDetails } = loadTemplateFunctions();
  for (const [line, score, tone, label] of [
    ["· 最快第一段（-0.17s） +2.0　第一段曾快過標準", "+2.0", "up", "頭段速度（-0.17s）"],
    ["· 頭段速度（+0.90s） -2.0　第一段明顯慢", "-2.0", "down", "頭段速度（+0.90s）"],
    ["· 頭段速度（+0.10s） 0　第一段接近標準", "0", "flat", "頭段速度（+0.10s）"],
    ["· 步速修正等級（近 3 仗修正平均: +1.4s） +0.7　接近標準平均", "+0.7", "up", "步速修正等級（近 3 仗修正平均: +1.4s）"],
    ["· L400 絕對值（23.86s） 0　末段一般（23.6–24.0s）", "0", "flat", "L400 絕對值（23.86s）"],
    ["· L400 絕對值（23.64s，上仗 23.27s 按負磅換算 +0.37s） 0　末段一般（23.6–24.0s）", "0", "flat", "L400 絕對值（23.64s，上仗 23.27s 按負磅換算 +0.37s）"],
    ["· 輸頭馬差距（近 3 仗平均 0.55 秒） +1.4　輸頭馬中等（0.3–0.8 秒）", "+1.4", "up", "輸頭馬差距（近 3 仗平均 0.55 秒）"],
    ["· 頭段速度(-0.17s) +2.0 第一段曾快過標準", "+2.0", "up", "頭段速度(-0.17s)"],
  ]) {
    const html = renderSubScoreDetails([{ text: line }], "");
    assert.ok(html.includes(`dim-adj--${tone}`), html);
    assert.ok(html.includes(`<span class="dim-adj__num">${score}</span>`), html);
    assert.ok(html.includes(label), html);
    assert.doesNotMatch(html, /最快第一段/);
  }
});

test("SGM quote expiry stops an already-rendered static recommendation", () => {
  const now = Date.now();
  const item = { id: "nba:quote", sport: "nba", event_date: "2099-01-01", event_name: "BOS @ LAL",
    market: "Same Game Multi", selection: "quoted combo", odds: 2, odds_status: "sportsbet_sgm_quoted",
    outcome: "pending", decision: "BET", bet_type: "combo", legs: [], metrics: {},
    sgm_quote: { captured_at: new Date(now - 400000).toISOString() },
    quote_expires_at: new Date(now - 100000).toISOString(), start_time_utc: "2099-01-01T00:00:00Z" };
  const data = { ...EMPTY_DASHBOARD_DATA, sports_feed: { sports: { nba: {
    validation_status: "valid", recommendations: [item] } } } };
  const { hasLiveSportsFeed, renderHistoryCard, renderInlineBetDraft } = loadTemplateFunctions(data);
  assert.equal(hasLiveSportsFeed("nba"), false);
  assert.doesNotMatch(renderHistoryCard(item, "nba"), /onsubmit=/);
  assert.match(renderInlineBetDraft(item, "nba"), /SGM 報價已過期/);
  const fresh = { ...item, sgm_quote: { captured_at: new Date(now - 1000).toISOString() },
    quote_expires_at: new Date(now + 299000).toISOString() };
  assert.match(renderHistoryCard(fresh, "nba"), /onsubmit=/);
  assert.match(renderHistoryCard(fresh, "nba"), /Sportsbet SGM 報價/);
});

test("expired SGM remains visible as analysis without any confirmation form", () => {
  const now = Date.now();
  const item = { id: "nba:analysis", sport: "nba", validation_status: "valid", event_date: "2099-01-01", event_name: "BKN @ CLE",
    market: "Same Game Multi", selection: "Verified two-leg SGM", odds: 3.5, odds_status: "sportsbet_sgm_quoted",
    outcome: "pending", decision: "BET", bet_type: "combo", legs: [{ selection: "First Star 20+" }, { selection: "Second Star 5+" }], metrics: {},
    sgm_quote: { captured_at: new Date(now-400000).toISOString() }, quote_expires_at: new Date(now-100000).toISOString(), start_time_utc: "2099-01-01T00:00:00Z" };
  const data = { ...EMPTY_DASHBOARD_DATA, sports_feed: { sports: { nba: { validation_status: "valid", recommendations: [item] } } } };
  const api=loadTemplateFunctions(data);
  assert.equal(api.hasLiveSportsFeed("nba"), false);
  const cards=api.sportsHistory("nba");
  assert.equal(cards.length,1);
  assert.equal(cards[0].analysis_only,true);
  assert.equal(cards[0].decision,"OBSERVE");
  const html=api.renderSportsHistory("nba");
  assert.match(html,/已保存 SGM 分析/);
  assert.match(html,/快照賠率（非即時）/);
  assert.match(html,/First Star 20\+/);
  assert.doesNotMatch(html,/onsubmit=/);
  assert.match(api.renderInlineBetDraft(cards[0],"nba"),/SGM 報價已過期/);
});

test("a blocked current feed may show proven published analysis without claiming live picks", () => {
  const card={ id:"nba:saved",sport:"nba",event_name:"BKN @ CLE",event_date:"2099-01-01",analysis_only:true,
    decision:"OBSERVE",outcome:"pending",bet_type:"combo",selection:"Saved SGM",odds:3.5,metrics:{},
    legs:[{selection:"Verified Player 20+"},{selection:"Other Player 5+"}],published_at:"2026-10-24T00:00:00Z" };
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{validation_status:"blocked",recommendations:[],analysis_cards:[card]}}}});
  assert.equal(api.hasLiveSportsFeed("nba"),false);
  assert.equal(api.sportsHistory("nba").length,1);
  const html=api.renderSportsHistory("nba");
  assert.match(html,/已驗證賽前 SGM 分析/);
  assert.doesNotMatch(html,/onsubmit=/);
  assert.doesNotMatch(html,/呢批係真實 Reflector 案例/);
});


test("malformed or future SGM quotes cannot become saved analysis", () => {
  const now=Date.now();
  const base={id:"nba:bad",sport:"nba",validation_status:"valid",odds_status:"sportsbet_sgm_quoted",decision:"BET",event_date:"2099-01-01",start_time_utc:"2099-01-01T00:00:00Z"};
  for (const quote of [
    {sgm_quote:{captured_at:"invalid"},quote_expires_at:new Date(now-1000).toISOString()},
    {sgm_quote:{captured_at:new Date(now+1000).toISOString()},quote_expires_at:new Date(now+300000).toISOString()},
    {sgm_quote:{captured_at:new Date(now-1000).toISOString()},quote_expires_at:"invalid"},
  ]) {
    const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{validation_status:"valid",recommendations:[{...base,...quote}]}}}});
    assert.equal(api.sportsAnalysisCards("nba").length,0);
    assert.equal(api.hasLiveSportsFeed("nba"),false);
  }
});


test("a completed NBA NO BET run explains zero qualified SGM above historical cases", () => {
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,
    sports_feed:{sports:{nba:{validation_status:"blocked",analysis_run_id:"nba:2026-10-25",warnings:["no_validated_nba_combos"],source_files:["Game_BKN_CLE_Full_Analysis.md"],recommendations:[]}}},
    sports_history:{nba:[{id:"old",sport:"nba",event_name:"old game",outcome:"review",legs:[],metrics:{}}]}});
  const html=api.renderSportsHistory("nba");
  assert.match(html,/2026-10-25 冇合格建議/);
  assert.match(html,/分析已完成/);
  assert.doesNotMatch(html,/分析未通過發佈檢查/);
});


test("latest NBA analysis replaces historical fallback even when no BET qualifies", () => {
  const latest={event_date:"2099-10-25",coverage:{analysed_games:1,review_candidates:1},games:[{
    game_tag:"BKN_CLE",event_name:"BKN @ CLE",status:"analysed",status_reason:"賽前分析已保存。",market_count:100,positive_ev_count:5,formal_sgm_count:0,
    report_markdown:"LATEST FULL GAME REPORT",player_markets:[{player:"Actual Star",market:"pts",line:20,odds:1.5,model_probability:.6,l10_hit_rate:.8,expected_value:-.1}],
    diagnostics:{player_candidates:90,positive_edge_candidates:5,positive_edge_and_l10_50:1,banker_funnel:{fallback:{remaining:{recent_hits:12,nonnegative_edge:0,reflector:0}}}},
    review_candidates:[{label:"較低倍率",analysis_only:true,decision:"OBSERVE",odds:1.8,quote_status:"expired",model_probability:.5,expected_value:-.1,
      reasons:["未通過正式投注閘"],legs:[{selection:"Actual Star PTS 20+",odds:1.5},{selection:"Another Star REB 5+",odds:1.4}]}]}]};
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{analysis_run_id:"nba:2099-10-25",validation_status:"blocked",recommendations:[],latest_analysis:latest}}},
    sports_history:{nba:[{id:"old",event_name:"OLD APRIL CASE",legs:[],metrics:{},outcome:"review"}]}});
  api.setSportsTab("roi");
  const html=api.renderSportsWorkspace("nba");
  assert.match(html,/賽前分析/);assert.match(html,/BKN @ CLE/);assert.match(html,/Actual Star PTS 20\+/);
  assert.match(html,/LATEST FULL GAME REPORT/);assert.match(html,/已過期，需刷新/);assert.match(html,/SGM 候選/);
  assert.match(html,/穩膽 fallback：近期命中率合格 12 腿/);assert.match(html,/同時非負 edge 0 腿/);
  assert.match(html,/真實組合價 ≥2.0/);
  assert.doesNotMatch(html,/OLD APRIL CASE/);assert.doesNotMatch(html,/Reflector/);assert.doesNotMatch(html,/onsubmit=/);
  api.setSportsTab("archive");assert.match(api.renderSportsWorkspace("nba"),/OLD APRIL CASE/);
  api.setSportsTab("roi");assert.match(api.renderSportsWorkspace("nba"),/LATEST FULL GAME REPORT/);
});

test("latest NBA view includes unopened and insufficient-data games", () => {
  const latest={event_date:"2099-10-25",coverage:{analysed_games:0,pending_games:2},games:[
    {event_name:"MIL @ PHI",status:"waiting_player_markets",status_reason:"球員市場未開"},
    {event_name:"MIA @ CHA",status:"data_insufficient",status_reason:"資料未達完整分析要求"}]};
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{validation_status:"blocked",recommendations:[],latest_analysis:latest}}}});
  api.setSportsTab("roi");
  const html=api.renderSportsWorkspace("nba");
  assert.match(html,/MIL @ PHI/);assert.match(html,/MIA @ CHA/);assert.match(html,/等候開盤/);assert.match(html,/資料不足/);
});


test("NBA dashboard embeds periods and counts only verified paper results", () => {
  const day=new Intl.DateTimeFormat('en-CA',{timeZone:'Australia/Sydney'}).format(new Date());
  const row=(id,state,odds,legs)=>({id,day,event_name:'BOS @ NYK',stake:1,odds,state,legs});
  const legs=[{player:'<script>alert(1)</script>',stat:'PTS',line:20,state:'won',actual:25},{player:'Other',stat:'REB',line:6,state:'lost',actual:4}];
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[row('a','won',2.5,[legs[0]]),row('b','lost',2.2,legs),row('c','pending',2.4,[{...legs[0],state:'pending'}]),row('d','unpriced',2.3,[{...legs[0],state:'void'}])]}}}}});
  const rows=api.nbaRecords(), metrics=api.nbaStats(rows);
  assert.equal(metrics.n,4);assert.equal(metrics.decided,2);assert.equal(metrics.wins,1);
  assert.equal(metrics.profit,.5);assert.equal(metrics.roi,25);
  assert.equal(metrics.legN,3);assert.equal(metrics.legWins,2);
  const html=api.renderSportsWorkspace('nba');
  // Kelvin 2026-11-13: the main page shows today only.
  assert.doesNotMatch(html,/class="dashboard-periods"|setNbaPeriod/);assert.match(html,/今日投注表現/);assert.match(html,/\+25%/);
  assert.match(html,/每注 \$1/);assert.doesNotMatch(html,/<script>alert/);
  assert.match(html,/&lt;script&gt;/);assert.doesNotMatch(html,/示範結算/);
});

test("tonight's NBA cards for tomorrow's games show before midnight, later days do not",()=>{
  const shift=n=>{const d=new Date(new Intl.DateTimeFormat('en-CA',{timeZone:'Australia/Sydney'}).format(new Date())+'T12:00:00Z');d.setUTCDate(d.getUTCDate()+n);return d.toISOString().slice(0,10);};
  const row=(id,day)=>({id,day,event_name:'POR @ UTA',stake:1,odds:2.75,state:'pending',legs:[{player:'Jrue Holiday',stat:'REB',line:4,state:'pending'}]});
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[row('today',shift(0)),row('tomorrow',shift(1)),row('later',shift(2))]}}}}});
  assert.equal(api.nbaSelectRows('day').map(r=>r.id).sort().join(),'today,tomorrow');
  assert.equal(api.nbaSelectRows('all').map(r=>r.id).sort().join(),'today,tomorrow');
});

test("today's settled NBA cards leave 今日投注 once tomorrow's slate is out, but stay while any is open",()=>{
  const shift=n=>{const d=new Date(new Intl.DateTimeFormat('en-CA',{timeZone:'Australia/Sydney'}).format(new Date())+'T12:00:00Z');d.setUTCDate(d.getUTCDate()+n);return d.toISOString().slice(0,10);};
  const row=(id,day,state)=>({id,day,event_name:'POR @ UTA',stake:1,odds:2.75,state,legs:[{player:'Jrue Holiday',stat:'REB',line:4,state:state==='pending'?'pending':state}]});
  const load=records=>loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records}}}}});
  let api=load([row('a',shift(0),'lost'),row('b',shift(0),'won'),row('c',shift(1),'pending')]);
  assert.equal(api.nbaSelectRows('day').map(r=>r.id).sort().join(),'c');
  assert.equal(api.nbaSelectRows('all').map(r=>r.id).sort().join(),'a,b,c');
  api=load([row('a',shift(0),'lost'),row('b',shift(0),'pending'),row('c',shift(1),'pending')]);
  assert.equal(api.nbaSelectRows('day').map(r=>r.id).sort().join(),'a,b,c');
  api=load([row('a',shift(0),'lost'),row('b',shift(0),'won')]);
  assert.equal(api.nbaSelectRows('day').map(r=>r.id).sort().join(),'a,b');
});

test("missing NBA evidence shows unavailable rather than a zero-return claim",()=>{
  const api=loadTemplateFunctions(EMPTY_DASHBOARD_DATA),html=api.renderSportsWorkspace('nba');
  assert.match(html,/紀錄暫未能讀取/);assert.doesNotMatch(html,/ROI<\/span>/);
});



test("expired saved Kawhi Barrett analysis never appears above the latest slate",()=>{
 const card={id:'nba:2099-10-26:TOR_MIN:combo:1',sport:'nba',event_date:'2099-10-26',event_name:'TOR @ MIN',analysis_only:true,decision:'OBSERVE',validation_status:'analysis_only',odds_status:'published_snapshot_price',odds:3.5,legs:[{selection:'Kawhi Leonard REB 6+'},{selection:'RJ Barrett PTS 20+'}]};
 const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{validation_status:'blocked',recommendations:[],analysis_cards:[card],latest_analysis:{event_date:'2099-10-26',coverage:{analysed_games:1},games:[{event_name:'TOR @ MIN',status:'analysed',market_count:0,formal_sgm_count:0,review_candidates:[],player_markets:[]}]}}}}});
 api.setSportsTabForTest('roi');const html=api.renderSportsWorkspace('nba');
 assert.match(html,/TOR @ MIN/);assert.doesNotMatch(html,/Kawhi Leonard|RJ Barrett|已驗證 SGM/);
 assert.equal(api.sportsAnalysisCards('nba').length,1); // Archived evidence remains intact.
});


test("Sydney history labels preserve winter dates without a hard-coded DST offset",()=>{
 const api=loadTemplateFunctions(EMPTY_DASHBOARD_DATA);
 assert.match(api.nbaShortDate('2026-07-25'),/25\/7/);
 assert.match(api.nbaShortDate('2026-10-25'),/25\/10/);
});


test("NBA refreshes read-only tracking and analysis views while preserving drafts and preventing edge reload loops",()=>{
 const api=loadTemplateFunctions(EMPTY_DASHBOARD_DATA);
 api.showSport('nba');api.setVisibilityForTest('visible');
 assert.equal(api.nbaShouldAutoRefresh('new-version'),true);
 api.setSportsTabForTest('archive');assert.equal(api.nbaShouldAutoRefresh('new-version'),true);
 api.setSportsTabForTest('bets');assert.equal(api.nbaShouldAutoRefresh('new-version'),false);
 api.setSportsTabForTest('roi');assert.equal(api.nbaShouldAutoRefresh('new-version'),true);
 api.setSportsTabForTest('history');api.setFocusedElementForTest({tagName:'INPUT'});
 assert.equal(api.nbaShouldAutoRefresh('new-version'),false);
 api.setFocusedElementForTest(null);api.setSeenAutoVersionForTest('new-version');
 assert.equal(api.nbaShouldAutoRefresh('new-version'),false);
 assert.equal(api.nbaShouldAutoRefresh('next-version'),true);
 api.setVisibilityForTest('hidden');assert.equal(api.nbaShouldAutoRefresh('next-version'),false);
});


test("a newly deployed result refreshes NBA tracking once and stores the selected view",async()=>{
 const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,meta:{generated_at:'2000-01-01T00:00:00'}});
 api.showSport('nba');api.setSportsTabForTest('archive');api.setVisibilityForTest('visible');
 let reloads=0;api.setReloadForTest(()=>{reloads++});
 api.setFetchForTest(async()=>new Response(JSON.stringify({generated_at:'2000-01-02T00:00:00'}),{status:200}));
 await api.checkForNewSnapshot();assert.equal(reloads,1);
 api.resetSnapshotClockForTest();await api.checkForNewSnapshot();assert.equal(reloads,1);
});


test("history has embedded week month all only, never today's dashboard heading",()=>{
 const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[]}}}}});
 api.setSportsTabForTest('archive');const html=api.renderSportsWorkspace('nba');
 assert.match(html,/歷史投注表現/);assert.match(html,/累積淨利/);assert.doesNotMatch(html,/今日投注表現|setNbaPeriod\('history','day'\)/);
 for(const period of ['week','month','all']) assert.ok(html.includes("setNbaPeriod('history','"+period+"')"));
 assert.match(html,/class="dashboard-periods"/);
});

test("research candidates including unquoted legs are tracked without invented ROI",()=>{
 const day=new Intl.DateTimeFormat('en-CA',{timeZone:'Australia/Sydney'}).format(new Date());
 const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[{id:'r',day,event_name:'BOS @ NYK',stake:1,odds:null,state:'unpriced',tracking_kind:'research',legs:[{player:'Test',stat:'PTS',line:20,state:'won',actual:25}]}]}}}}});
 const stats=api.nbaStats(api.nbaRecords());assert.equal(stats.n,1);assert.equal(stats.legWins,1);assert.equal(stats.roi,null);assert.equal(stats.sgm,100);
 const html=api.renderSportsWorkspace('nba');assert.match(html,/研究候選/);assert.match(html,/待核價/);assert.match(html,/expanded-legs/);assert.doesNotMatch(html,/累積淨利|dashboard-chart|查看 1 腳及賽果/);assert.match(html,/球衣/);assert.doesNotMatch(html,/null 倍/);
});


test("NBA jerseys are shaded vests with each club's wordmark and colours",()=>{
 const api=loadTemplateFunctions(EMPTY_DASHBOARD_DATA);
 assert.match(api.nbaJersey('LAL'),/LAKERS/);assert.match(api.nbaJersey('BOS'),/CELTICS/);
 assert.match(api.nbaJersey('NYK'),/NEW YORK/);assert.match(api.nbaJersey('LAL'),/#FDB927/);
 assert.match(api.nbaJersey('BOS'),/id="nba-kit-BOS-b"/);assert.doesNotMatch(api.nbaJersey('LAL'),/nba-kit-BOS/);
 assert.match(api.nbaJersey('<script>'),/NBA 球衣/);assert.doesNotMatch(api.nbaJersey('<script>'),/<script>|https?:/);
});

test("NBA ROI starts on October 25 and continues across model versions",()=>{
 const row=(id,day,model_version)=>({id,day,model_version,event_name:'BOS @ NYK',stake:1,odds:2.5,state:'won',legs:[{player:'Test',stat:'PTS',line:20,state:'won',actual:25}]});
 const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[row('legacy','2026-10-24','v0'),row('first','2026-10-25','v1'),row('next','2026-10-26','v2')]}}}}});
 const rows=api.nbaRecords();assert.equal(rows.length,2);assert.equal(api.nbaStats(rows).profit,3);
 api.setSportsTabForTest('archive');assert.match(api.renderSportsWorkspace('nba'),/2026-10-25 起；模型升級不會清零/);
});


test("new NBA analysis reloads an open pregame view once and restores that tab",async()=>{
 const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,meta:{generated_at:'2000-01-01T00:00:00'}});
 api.showSport('nba');api.setSportsTabForTest('roi');api.setVisibilityForTest('visible');
 let reloads=0;api.setReloadForTest(()=>{reloads++});
 api.setFetchForTest(async()=>new Response(JSON.stringify({generated_at:'2000-01-02T00:00:00'}),{status:200}));
 await api.checkForNewSnapshot();assert.equal(reloads,1);
 api.showSport('nba');api.restoreNbaTrackingView();assert.equal(api.getSportsTabForTest(),'history');   // 賽前分析 lives on the main page now
 api.resetSnapshotClockForTest();await api.checkForNewSnapshot();assert.equal(reloads,1);
});

test("manual NBA snapshot refresh restores the pregame tab",async()=>{
 const api=loadTemplateFunctions(EMPTY_DASHBOARD_DATA);
 api.showSport('nba');api.setSportsTabForTest('roi');
 let reloads=0;api.setReloadForTest(()=>{reloads++});
 await api.reloadSnapshot();assert.equal(reloads,1);
 api.showSport('nba');api.restoreNbaTrackingView();assert.equal(api.getSportsTabForTest(),'history');   // 賽前分析 lives on the main page now
});

test("race pattern labels the HKJC track segment as 場地", () => {
  const { splitBattlefieldRacePattern } = loadTemplateFunctions();
  const parts = splitBattlefieldRacePattern("第四班 / 1200m / 沙田全天候跑道 / HKJC");
  assert.equal(parts.map(part => part.label).join("/"), "班次/路程/場地/賽區");
  assert.equal(parts[2].value, "沙田全天候跑道");
});


test("Tennis 今日投注 shows only the newest card once tomorrow's 精選 are out",()=>{
  const shift=n=>{const d=new Date(new Intl.DateTimeFormat('en-CA',{timeZone:'Australia/Sydney'}).format(new Date())+'T12:00:00Z');d.setUTCDate(d.getUTCDate()+n);return d.toISOString().slice(0,10);};
  const row=(id,day,kind,event)=>({id,day,event_name:event,selection:'A',market:'first_set_winner',kind,state:'pending',odds:1.9,legs:[]});
  const yesterday=[row('f0',shift(-1),'featured','Yday Alpha vs Beta')];
  const today=[row('f1',shift(0),'featured','Today Gamma vs Delta'),row('p1',shift(0),'prop','Today Paper vs Prop')];
  const tomorrow=[row('f2',shift(1),'featured','Tmrw Epsilon vs Zeta'),row('p2',shift(1),'prop','Tmrw Paper vs Prop')];
  const load=records=>{const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{tennis:{tracking:{status:'valid',records}}}}});api.setSportsTabForTest('history');return api;};
  let api=load([...yesterday,...today]);
  let html=api.renderSportsWorkspace('tennis');
  assert.match(html,/Today Gamma</);assert.doesNotMatch(html,/Yday Alpha/);
  assert.equal(api.tennisSelectRows(true).map(r=>r.id).join(),'f1,p1');
  api=load([...yesterday,...today,...tomorrow]);
  html=api.renderSportsWorkspace('tennis');
  assert.match(html,/Tmrw Epsilon</);assert.doesNotMatch(html,/Today Gamma/);
  assert.equal(api.tennisSelectRows(true).map(r=>r.id).join(),'f2,p2');
  api.setSportsTabForTest('archive');
  assert.match(api.renderSportsWorkspace('tennis'),/Today Gamma</);
});

test('Tennis tracks all saved rows with pagination and search, including old and future dates',()=>{
  const records=Array.from({length:65},(_,i)=>({id:'tennis:prop:'+i,day:i===64?'2099-01-01':'2020-01-01',event_name:'Player '+i+' vs B',selection:'Over 3.5',market:'aces',kind:'prop',state:'pending',point_in_time:false,odds:2,legs:[]}));
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{tennis:{tracking:{status:'valid',records}}}}});
  api.setSportsTabForTest('archive');
  assert.equal(api.tennisSelectRows(false).length,65);
  let html=api.renderSportsWorkspace('tennis');
  assert.match(html,/顯示 50／65 筆/);
  assert.match(html,/載入更多 50 筆/);
  api.tennisLoadMore();html=api.renderSportsWorkspace('tennis');
  assert.match(html,/顯示 65／65 筆/);
  api.setTennisFilter('search','Player 64');
  assert.equal(api.tennisSelectRows(false).length,1);
  assert.match(api.renderSportsWorkspace('tennis'),/2099-01-01/);
});

test('Tennis ROI excludes untimed, unpriced and void stakes without hiding their records',()=>{
  const api=loadTemplateFunctions();
  const rows=[{state:'won',point_in_time:true,odds:2,unit_profit:1},
    {state:'won',point_in_time:false,odds:50,unit_profit:49},
    {state:'void',point_in_time:true,odds:2,unit_profit:0},
    {state:'lost',point_in_time:true,odds:null,unit_profit:-1}];
  const stats=api.tennisStats(rows);
  assert.equal(stats.n,4);assert.equal(stats.done,1);assert.equal(stats.profit,1);assert.equal(stats.roi,100);
  assert.equal(api.tennisPnl(rows[1]),null);
  assert.equal(api.tennisPnl(rows[3]),null);
});

test('Tennis uses the NBA overview hierarchy and escapes saved source text',()=>{
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{tennis:{tracking:{status:'valid',records:[{id:'tennis:prop:1',day:'2026-01-01',event_name:'<img src=x onerror=alert(1)>',selection:'A',kind:'prop',state:'pending',legs:[]}]}}}}});
  api.setSportsTabForTest('archive');const html=api.renderSportsWorkspace('tennis');
  for(const label of ['Tennis 模型投注總覽','今日投注','歷史投注','賽前分析','實際投注','tracking-dashboard','dashboard-metrics'])assert.ok(html.includes(label));
  assert.match(html,/&lt;img/);assert.doesNotMatch(html,/<img src=x/);
});

test('a transient ledger failure preserves every last loaded actual wager',async()=>{
  const api=loadTemplateFunctions();
  const bets=Object.fromEntries(Array.from({length:6},(_,i)=>['bet'+i,{id:'bet'+i,sport:'tennis',event_name:'Actual '+i,event_date:'2026-10-26',selection:'A',market:'Match Winner',stake:1,odds:2,status:'pending'}]));
  api.setFetchForTest(async()=>new Response(JSON.stringify(bets),{status:200}));
  await api.loadSportsBetLedger();
  api.setFetchForTest(async()=>{throw new Error('offline');});
  await api.loadSportsBetLedger();
  api.setSportsTabForTest('bets');const html=api.renderSportsWorkspace('tennis');
  for(let i=0;i<6;i++)assert.ok(html.includes('Actual '+i));
  assert.match(html,/保留上次已載入紀錄/);
});


test('Tennis bookmarks restore whitelisted tabs and filters without executing query text',()=>{
 const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{tennis:{tracking:{status:'valid',records:[{id:'a',day:'2026-01-01',event_name:'A&B vs C',selection:'A',market:'aces',kind:'prop',state:'pending'}]}}}}});
 api.setLocationSearchForTest('?sport=tennis&tennis_tab=archive&tennis_kind=prop&tennis_q=A%26B');
 api.restoreTennisView();
 assert.equal(api.getSportsTabForTest(),'archive');assert.equal(api.tennisSelectRows(false).length,1);
 api.setLocationSearchForTest('?sport=tennis&tennis_tab=invalid&tennis_kind=invalid');api.restoreTennisView();
 assert.equal(api.getSportsTabForTest(),'history');
});


test('an authoritative empty cloud ledger stays empty on failure instead of resurrecting local deletions',async()=>{
 const api=loadTemplateFunctions();
 api.setLocalStorageForTest('wc_sports_bets',[{id:'deleted',sport:'tennis',event_name:'Deleted old wager'}]);
 api.setFetchForTest(async()=>new Response('{}',{status:200}));await api.loadSportsBetLedger();
 api.setFetchForTest(async()=>{throw new Error('offline');});await api.loadSportsBetLedger();
 api.setSportsTabForTest('bets');const html=api.renderSportsWorkspace('tennis');
 assert.doesNotMatch(html,/Deleted old wager/);assert.match(html,/保留上次已載入紀錄/);
});


test('native placed Tennis wagers remain visible even when the dashboard ledger is empty',()=>{
 const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{tennis:{tracking:{status:'valid',records:[],actual_bets:[{id:'tennis:live:1',event_name:'Native actual A vs B',selection:'A',state:'won',odds:2.2,stake_aud:25,currency:'AUD'}]}}}}});
 api.setSportsTabForTest('bets');const html=api.renderSportsWorkspace('tennis');
 assert.match(html,/實際投注 \(1\)/);assert.match(html,/Native actual A vs B/);assert.doesNotMatch(html,/未有投注記錄。/);
});


test('Tennis search indexes the Chinese market labels users actually see',()=>{
 const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{tennis:{tracking:{status:'valid',records:[{id:'df',day:'2026-01-01',event_name:'Player A vs B',selection:'Under 4.5',market:'player_double_faults',kind:'prop',state:'pending',legs:[]}]}}}}});
 api.setTennisFilter('search','雙發');api.setSportsTabForTest('archive');
 assert.equal(api.tennisSelectRows(false).length,1);
 assert.match(api.renderSportsWorkspace('tennis'),/球員雙發失誤/);
});


test('an unavailable Tennis source is not presented as a zero-return dashboard',()=>{
 const api=loadTemplateFunctions();api.setSportsTabForTest('archive');
 const html=api.renderSportsWorkspace('tennis');
 assert.match(html,/模型投注來源暫未能讀取/);assert.doesNotMatch(html,/class="tracking-dashboard"/);
});

test('Tennis cards separate both players from the pick and label simulated returns',()=>{
 const api=loadTemplateFunctions();
 const html=api.tennisRenderBets([{id:'card',event_name:'Daniel Milavsky vs Harry Wendelken',selection:'Harry Wendelken (+2.5)',market:'player_game_handicap',kind:'prop',state:'lost',point_in_time:false,odds:1.67,model_probability:0.551,legs:[]}]);
 assert.match(html,/<h3>Daniel Milavsky<\/h3>/);assert.match(html,/<h3>Harry Wendelken<\/h3>/);
 assert.match(html,/模型選擇/);assert.match(html,/球員局數讓分/);assert.match(html,/Harry Wendelken \(\+2.5\)/);
 assert.match(html,/每 \$1 模擬損益/);assert.match(html,/未計入 ROI/);assert.doesNotMatch(html,/tennis-ball/);
});

test('Tennis ambiguous fixtures and combos never invent two player identities',()=>{
 const api=loadTemplateFunctions();
 for(const row of [{event_name:'A vs B vs C',kind:'prop'},{event_name:'? vs B',kind:'match'},{event_name:'A vs B',kind:'combo'}]){
  const html=api.tennisRenderBets([{...row,selection:'<script>bad()</script>',state:'pending',legs:[]}]);
  assert.doesNotMatch(html,/aria-label="對賽球員"/);assert.match(html,/tennis-fixture-label/);
  assert.doesNotMatch(html,/<script>bad/);assert.match(html,/&lt;script&gt;/);
 }
});

test('Tennis combo cards show each leg with its fixture and market before source details',()=>{
 const api=loadTemplateFunctions();
 const html=api.tennisRenderBets([{kind:'combo',event_name:'First source label',selection:'Over 0.5 + Over 0.5',state:'pending',legs:[{selection:'Over 0.5',market:'player_aces',event_name:'A vs B'},{selection:'Over 0.5',market:'player_double_faults',event_name:'C vs D'}]}]);
 const visible=html.split('<details>')[0];
 for(const text of ['2 腳跨場組合','A vs B','C vs D','球員 Ace 數','球員雙發失誤'])assert.ok(visible.includes(text));
 assert.match(html,/來源標示 First source label/);
});

test('Tennis player props name the subject and remove A/B marker spacing',()=>{
 const api=loadTemplateFunctions();
 const row={event_name:'Daniil Ostapenkov vs Patrick Maloney',selection:'Yes',market:'player_win_a_set_1988',subject_player_name:'Daniil Ostapenkov',kind:'prop',state:'pending',legs:[]};
 const html=api.tennisRenderBets([row]);
 assert.match(html,/Daniil Ostapenkov · 贏至少一盤/);assert.doesNotMatch(html,/tennis-player-marker/);assert.doesNotMatch(html,/>Yes</);
 assert.match(api.tennisRenderBets([{...row,subject_player_name:'Patrick Maloney',selection:'No'}]),/Patrick Maloney · 一盤都唔贏/);
 assert.match(api.tennisRenderBets([{...row,subject_player_name:null}]),/球員待核實 · 贏至少一盤/);
 assert.match(api.tennisRenderBets([{...row,subject_player_name:'<script>bad</script>'}]),/&lt;script&gt;bad&lt;\/script&gt;/);
});

test('named Tennis handicap selections override a different model reference player',()=>{
 const api=loadTemplateFunctions();
 for(const [market,selection] of [
  ['player_game_handicap_1.5','Juan Manuel La Serna (-1.5)'],
  ['player_game_handicap_3.5','Juan Manuel La Serna (+3.5)'],
  ['player_set_handicap_1.5','Juan Manuel La Serna (-1.5)'],
  ['player_first_set_game_handicap_1.5','Juan Manuel La Serna (-1.5)'],
  ['first_set_winner','Juan Manuel La Serna']]){
  const row={event_name:'Nick Hardt vs Juan Manuel La Serna',selection,subject_player_name:'Nick Hardt',market,kind:'prop',state:'pending',legs:[]};
  const html=api.tennisRenderBets([row]);
  const pick=html.split('class="tennis-pick-panel"')[1].split('class="tennis-card-evidence')[0];
  assert.ok(pick.includes(selection));assert.doesNotMatch(pick,/Nick Hardt/);
 }
});

test('combo legs preserve named selections despite reference-player metadata',()=>{
 const api=loadTemplateFunctions();
 const html=api.tennisRenderBets([{kind:'combo',state:'pending',legs:[{selection:'Juan Manuel La Serna (-1.5)',subject_player_name:'Nick Hardt',market:'player_game_handicap_1.5',event_name:'Nick Hardt vs Juan Manuel La Serna'},{selection:'Yes',subject_player_name:'Daniil Ostapenkov',market:'player_win_a_set_1988',event_name:'Daniil Ostapenkov vs Patrick Maloney'}]}]);
 assert.match(html,/<strong>Juan Manuel La Serna \(-1\.5\)<\/strong>/);
 assert.match(html,/<strong>Daniil Ostapenkov · 贏至少一盤<\/strong>/);
 assert.doesNotMatch(html,/Nick Hardt · Juan Manuel/);
});

test('unnamed individual totals retain subject context without adding one to match totals',()=>{
 const api=loadTemplateFunctions();
 const row={event_name:'Nick Hardt vs Juan Manuel La Serna',selection:'Under 12.5',subject_player_name:'Juan Manuel La Serna',kind:'prop',state:'pending',legs:[]};
 assert.match(api.tennisRenderBets([{...row,market:'player_total_games_12.5'}]),/Juan Manuel La Serna · Under 12.5/);
 const match=api.tennisRenderBets([{...row,market:'total_games'}]).split('class="tennis-pick-panel"')[1].split('class="tennis-card-evidence')[0];
 assert.doesNotMatch(match,/Juan Manuel La Serna/);assert.match(match,/Under 12.5/);
});

test('Tennis search includes every combo leg fixture and translated market',()=>{
 const row={id:'combo',kind:'combo',day:'2026-01-01',event_name:'A vs B',selection:'Over 3.5',market:'跨場組合',state:'lost',legs:[{event_name:'Roberto Carballes Baena vs Stefano Travaglia',selection:'Over 3.5',market:'player_aces',state:'unverified'}]};
 const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{tennis:{tracking:{status:'valid',records:[row]}}}}});
 api.setSportsTabForTest('archive');
 api.setTennisFilter('search','Roberto Carballes Baena');assert.equal(api.tennisSelectRows(false).length,1);
 api.setTennisFilter('search','球員 Ace 數');assert.equal(api.tennisSelectRows(false).length,1);
 api.setTennisFilter('search','unknown player xyz');assert.equal(api.tennisSelectRows(false).length,0);
 const html=api.tennisRenderBets([row]);assert.match(html,/待核實/);assert.doesNotMatch(html,/待結算/);
});

test('Tennis financial inconsistencies remain visible with explicit ROI exclusion',()=>{
 const api=loadTemplateFunctions();
 const row={id:'bad',kind:'combo',state:'won',selection:'A',odds:3,point_in_time:true,unit_profit:null,integrity_note:'歷史注碼／盈虧待核實',legs:[]};
 const html=api.tennisRenderBets([row]);
 assert.match(html,/歷史注碼／盈虧待核實/);assert.match(html,/未計入 ROI/);
 assert.equal(api.tennisStats([row]).done,0);
});

// 2026-10-31: tennis history and per-horse prose now travel gzip-packed
// (generate_static.pack_for_transport) to stay under Cloudflare's 25 MiB
// per-file limit. The page must restore them losslessly before rendering.
const pack = (value) => zlib.gzipSync(Buffer.from(JSON.stringify(value), "utf8")).toString("base64");

test("packed horse fields and tennis tracking are restored before render", async () => {
  const readout = [{label: "段速", text: "末段 22.1 秒"}];
  const data = {
    meetings: [], consensus: {}, roi: {},
    races: {"2026-10-31|Randwick": {
      horse_fields_gzip: pack({"Kelvin|AU|0|1": {raw_text: "### No.2\n完整分析", data_readout: readout}}),
      races_by_analyst: {"Kelvin|AU": [{race_number: 1, horses: [{horse_number: 1}, {horse_number: 2, score: 80}]}]},
    }},
    sports_feed: {sports: {tennis: {tracking: {status: "valid", records_count: 2,
      records_gzip: pack([{id: "a", state: "won"}, {id: "b", state: "lost"}])}}}},
  };
  const api = loadTemplateFunctions(data);
  await api.unpackDashboardData();          // the page's own DASHBOARD_DATA
  assert.deepEqual(api.tennisRows().map(r => r.id), ["a", "b"]);
  await api.unpackDashboardData(data);
  const horse = data.races["2026-10-31|Randwick"].races_by_analyst["Kelvin|AU"][0].horses[1];
  assert.equal(horse.raw_text, "### No.2\n完整分析");
  assert.deepEqual(horse.data_readout, readout);
  assert.equal(horse.score, 80);
  assert.equal("horse_fields_gzip" in data.races["2026-10-31|Randwick"], false);
});

test("corrupt packed tennis tracking surfaces a warning instead of an empty ledger", async () => {
  const data = {meetings: [], races: {}, consensus: {}, roi: {},
    sports_feed: {sports: {tennis: {tracking: {status: "valid", records_gzip: "bm90LWd6aXA="}}}}};
  const api = loadTemplateFunctions(data);
  // 呢個測試故意餵壞資料；接住 console.warn，唔好喺 release gate log 印出一段似真錯誤嘅 stack（2026-11-13）。
  const warned = [];
  const realWarn = console.warn;
  console.warn = (...args) => warned.push(String(args[0]));
  try {
    await api.unpackDashboardData();
  } finally {
    console.warn = realWarn;
  }
  assert.deepEqual(warned, ["packed tennis tracking failed"]);
  assert.equal(api.tennisRows().length, 0);
  assert.ok(api.tennisTrackingFeed().warnings.includes("tracking_records_unpack_failed"));
});

// 2026-10-31: a Saturday carried 16 AU meetings as identical cards in publish
// order. AU now groups by official tier and sorts by first jump; a separate
// 即將開跑 tab lists every race by start time.
const T0 = Date.parse("2026-10-31T02:00:00Z") / 1000;          // 13:00 Sydney (AEDT)
function auRace(number, start, extra = {}) {
  return {race_number: number, start_time: start, distance: "1200m", race_class: "BM64", horses_count: 10,
          top_picks: [{horse_number: number, horse_name: `Pick ${number}`, grade: "A-"}], horses: [], ...extra};
}
function auData() {
  const meetings = [
    {date: "2026-10-31", venue: "Dubbo", region: "au", state: "NSW", tier: "country"},
    {date: "2026-10-31", venue: "Randwick", region: "au", state: "NSW", tier: "metro"},
    {date: "2026-10-31", venue: "Newcastle", region: "au", state: "NSW", tier: "provincial"},
    {date: "2026-10-31", venue: "Flemington", region: "au", state: "VIC", tier: "metro"},
  ];
  const races = {
    "2026-10-31|Dubbo": {races_by_analyst: {Kelvin: [auRace(1, T0 - 3600), auRace(2, T0 + 600), auRace(3, null, {abandoned: true})]}},
    "2026-10-31|Randwick": {races_by_analyst: {Kelvin: [auRace(1, T0 + 1200), auRace(2, T0 + 3000)]}},
    "2026-10-31|Newcastle": {races_by_analyst: {Kelvin: [auRace(1, T0 + 900)]}},
    "2026-10-31|Flemington": {races_by_analyst: {Kelvin: [auRace(1, T0 + 300)]}},
  };
  return {meetings, races, consensus: {}, roi: {}};
}
function auApi() {
  const api = loadTemplateFunctions(auData());
  api.setNowForTest(T0 * 1000);
  api.setActiveRegionForTest("au");
  return api;
}

test("AU meetings are grouped 都會 / 省級 / 鄉鎮 and sorted by first jump", () => {
  const api = auApi();
  const html = api.renderAuMeetingList(auData().meetings);
  const labels = [...html.matchAll(/au-group__label">([^<]+)</g)].map(m => m[1]);
  assert.deepEqual(labels, ["都會", "省級", "鄉鎮"]);
  const venues = [...html.matchAll(/au-meet__venue">([^<]+)</g)].map(m => m[1]);
  assert.deepEqual(venues, ["Flemington", "Randwick", "Newcastle", "Dubbo"]);
  assert.match(html, /下一場 R2/);                    // Dubbo has started
});

test("pinned meetings move into their own group at the top", () => {
  const api = auApi();
  api.toggleAuPin("Dubbo");
  const html = api.renderAuMeetingList(auData().meetings);
  const labels = [...html.matchAll(/au-group__label">([^<]+)</g)].map(m => m[1]);
  assert.equal(labels[0], "⭐ 釘選");
  assert.ok(!labels.includes("鄉鎮"));
});

test("the default AU meeting is the top row, not the first one published", () => {
  const api = auApi();
  assert.equal(api.auDefaultMeeting(auData().meetings).venue, "Flemington");
});

test("timeline lists upcoming races by start time and marks the next one", () => {
  const api = auApi();
  const html = api.renderTimeline();
  const rows = [...html.matchAll(/tl-row tl-row--(\w+)[\s\S]*?tl-venue">([^<]+)<\/span><span class="tl-race">R(\d+)/g)]
    .map(m => `${m[1]}:${m[2]} R${m[3]}`);
  assert.deepEqual(rows, ["next:Flemington R1", "upcoming:Dubbo R2", "upcoming:Newcastle R1",
                          "upcoming:Randwick R1", "upcoming:Randwick R2"]);
  assert.match(html, /5 分鐘後/);
  assert.match(html, /已開跑／取消（2）/);           // Dubbo R1 ran, Dubbo R3 abandoned
});

test("timeline filter and past toggle", () => {
  const api = auApi();
  api.setTimelineFilter("metro");
  let html = api.renderTimeline();
  assert.equal((html.match(/class="tl-row /g) || []).length, 3);
  api.setTimelineFilter("all");
  api.toggleTimelinePast();
  html = api.renderTimeline();
  assert.match(html, /tl-row--abandoned/);
  assert.match(html, /取消/);
});

test("a race stays on 即將開跑 until one minute after its advertised start", () => {
  const api = auApi();
  api.setNowForTest((T0 + 300 + 30) * 1000);         // Flemington R1 was due 30s ago
  let html = api.renderTimeline();
  assert.match(html, /tl-row tl-row--next[\s\S]*?Flemington<\/span><span class="tl-race">R1/);
  assert.match(html, /到開跑時間/);
  api.setNowForTest((T0 + 300 + 61) * 1000);         // 61s late: off the list
  html = api.renderTimeline();
  assert.doesNotMatch(html.split("tl-past-toggle")[0], /Flemington<\/span><span class="tl-race">R1/);
});

test("HKJC race tiles show Hong Kong time, a last-hour countdown and grey out once run", () => {
  const api = loadTemplateFunctions({meetings: [], races: {}, consensus: {}, roi: {}});
  const hv = {date: "2026-11-01", venue: "HappyValley", region: "hkjc", analysts: ["Kelvin"]};
  const start = Date.parse("2026-11-01T04:45:00Z") / 1000;   // 12:45 HKT, 15:45 AEDT
  api.setNowForTest((start - 20 * 60) * 1000);
  let html = api.renderRaceCard(hv, {race_number: 1, start_time: start, distance: "1200m", horses_count: 12}, false);
  assert.match(html, /rcard__time">12:45</);
  assert.match(html, /rcard__tag">20 分鐘</);
  api.setNowForTest((start + 61) * 1000);
  html = api.renderRaceCard(hv, {race_number: 1, start_time: start, distance: "1200m", horses_count: 12}, false);
  assert.match(html, /rcard rcard--past/);
  assert.doesNotMatch(html, /rcard__tag/);
});

test("race board rows are balanced: ten races sit five and five, never one orphan", () => {
  const api = loadTemplateFunctions({meetings: [], races: {}, consensus: {}, roi: {}});
  assert.equal(api.raceBoardColumns(10), 5);
  assert.equal(api.raceBoardColumns(11), 6);
  assert.equal(api.raceBoardColumns(9), 5);
  assert.equal(api.raceBoardColumns(6), 6);
  // Phones: three a row unless that strands one tile.
  assert.equal(api.raceBoardColumnsPhone(10), 2);
  assert.equal(api.raceBoardColumnsPhone(7), 2);
  assert.equal(api.raceBoardColumnsPhone(9), 3);
  assert.equal(api.raceBoardColumnsPhone(11), 3);
});

test("racing tabs reload onto a new snapshot only when nothing is in flight", () => {
  // 2026-11-01: phones kept an old cached build with no jump times because the
  // racing tabs only ever offered a pill.
  const api = loadTemplateFunctions();
  api.setVisibilityForTest("visible");
  assert.equal(api.racingShouldAutoRefresh("v2"), true);
  api.setFocusedElementForTest({ tagName: "INPUT" });                 // typing odds
  assert.equal(api.racingShouldAutoRefresh("v2"), false);
  api.setFocusedElementForTest(null);
  api.setPendingBetSyncForTest(true);                                  // bet not yet synced
  assert.equal(api.racingShouldAutoRefresh("v2"), false);
  api.setPendingBetSyncForTest(false);
  api.setSeenAutoVersionForTest("x");
  api.setVisibilityForTest("hidden");
  assert.equal(api.racingShouldAutoRefresh("v2"), false);
});

test("timeline 睇直播 links to the Sportsbet race page, only for races still to run", () => {
  const data = auData();
  const watch = (id, sky) => ({url: `https://www.sportsbet.com.au/horse-racing/australia-nz/x/race-1-${id}`, sky});
  data.races["2026-10-31|Flemington"].races_by_analyst.Kelvin[0].watch = watch(111, "1");
  data.races["2026-10-31|Newcastle"].races_by_analyst.Kelvin[0].watch = watch(222, null);
  data.races["2026-10-31|Dubbo"].races_by_analyst.Kelvin[0].watch = watch(333, "2");     // already run
  data.races["2026-10-31|Randwick"].races_by_analyst.Kelvin[0].watch =
    {url: "https://evil.example/stream.m3u8", sky: "1"};                                 // never an arbitrary host
  const api = loadTemplateFunctions(data);
  api.setNowForTest(T0 * 1000);
  api.setActiveRegionForTest("au");
  api.toggleTimelinePast();
  const html = api.renderTimeline();
  assert.match(html, /<a class="watch-btn" href="https:\/\/www\.sportsbet\.com\.au\/[^"]*race-1-111" target="_blank" rel="noopener noreferrer"[\s\S]*?▶ Sky 1<\/a>/);
  assert.match(html, /race-1-222"[\s\S]*?▶ 直播<\/a>/);
  assert.doesNotMatch(html, /race-1-333/);
  assert.doesNotMatch(html, /evil\.example/);
  assert.match(html, /onclick="event\.stopPropagation\(\)"/);   // tapping it never opens the race row
});

test("NBA week is Monday–Sunday and month is the calendar month, with past months comparable",()=>{
  const api=loadTemplateFunctions(EMPTY_DASHBOARD_DATA),p=api.nbaPeriodsNow();
  const dow=d=>new Date(d+'T12:00:00Z').getUTCDay();
  assert.equal(dow(p.week[0]),1);assert.equal(dow(p.week[2]),0);
  assert.equal(p.month[0].slice(8),'01');
  const next=new Date(p.month[2]+'T12:00:00Z');next.setUTCDate(next.getUTCDate()+1);assert.equal(next.getUTCDate(),1);
  assert.deepEqual([...api.nbaPeriodRange('m:2026-02')].filter((_,i)=>i!==1),['2026-02-01','2026-02-28']);
  assert.equal(api.nbaPeriodRange('m:2026-13'),undefined);
});

test("a void NBA slip stays on the list but is not counted as a bet or in ROI",()=>{
  const leg=state=>({player:'Jrue Holiday',stat:'REB',line:4,state});
  const records=[{id:'v',day:'2026-10-26',event_name:'TOR @ LAC',stake:1,odds:3,state:'void',legs:[leg('void'),leg('won')]},
    {id:'w',day:'2026-10-26',event_name:'POR @ UTA',stake:1,odds:2.5,state:'won',legs:[leg('won')]},
    {id:'l',day:'2026-11-01',event_name:'BOS @ HOU',stake:1,odds:2.5,state:'lost',legs:[leg('lost')]}];
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records}}}}});
  const s=api.nbaStats(api.nbaSelectRows('all'));
  assert.equal(s.n,2);assert.equal(s.voids,1);assert.equal(s.decided,2);assert.equal(s.roi,25);
  const oct=api.nbaStats(api.nbaSelectRows('m:2026-10'));assert.equal(oct.n,1);assert.equal(oct.roi,150);
  const html=api.nbaRenderMonths('m:2026-10');
  assert.match(html,/每月 ROI 比較/);assert.match(html,/2026 年 10 月/);assert.match(html,/2026 年 11 月/);assert.match(html,/1 作廢/);
});

test("HKJC 即場形勢 is a one-page race-day overview with results on a second tab, no odds or returns",()=>{
  const tally=(starts,w)=>({starts,w,top3:w[0]+w[1]+w[2],top4:w[0]+w[1]+w[2]+w[3]});
  const day=(d,venue)=>({day:d,venue,jockeys:[{name:'潘頓',...tally(3,[2,1,0,0])},{name:'<b>x</b>',...tally(1,[0,0,1,0])}],trainers:[{name:'伍鵬志',...tally(3,[1,0,1,0])}],combos:[{name:['潘頓','伍鵬志'],...tally(2,[1,0,0,0])}],bias:{draw:{inner:tally(4,[1,1,0,0]),middle:tally(3,[0,0,0,1]),outer:tally(2,[0,0,1,0])},style:{front:tally(3,[1,0,0,0]),middle:tally(3,[0,1,0,1]),back:tally(3,[0,0,1,0])}},races:[{race:1,distance:1200,rail:'C+3',going:'好地',class:'第四班',field:12,placed:[{pos:1,horse:'靖哥哥(K503)',jockey:'潘頓',trainer:'伍鵬志',draw:1,bucket:'inner',style:'front'}]}]});
  const data={status:'valid',latest_is_today:true,meetings:[day('2026-11-04','HV'),{...day('2026-11-01','ST'),jockeys:[{name:'舊騎師',...tally(1,[1,0,0,0])}]}]};
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,hkjc_insights:data});
  let html=api.renderHkjcInsights();
  for(const text of ['即場形勢','今日','騎師','練馬師','騎練合作','最旺騎師','最旺練馬師','場地偏差 · 頭馬','場地偏差 · 上名','潘頓','伍鵬志','內檔 1–4','放頭'])assert.ok(html.includes(text),text);
  assert.doesNotMatch(html,/頭馬放頭|頭馬內檔/);
  assert.match(html,/潘頓<span class="ins-x">×<\/span>伍鵬志/);assert.doesNotMatch(html,/<b>x<\/b>/);
  assert.doesNotMatch(html,/ROI|win_odds|\$\d|本季|近 30 日/);assert.doesNotMatch(html,/舊騎師/);
  api.setInsights('day','2026-11-01');html=api.renderHkjcInsights();assert.match(html,/舊騎師/);assert.doesNotMatch(html,/今日即場更新/);
  api.setInsights('tab','results');html=api.renderHkjcInsights();assert.match(html,/第 1 場/);assert.match(html,/靖哥哥/);assert.doesNotMatch(html,/最旺騎師/);
  assert.match(loadTemplateFunctions(EMPTY_DASHBOARD_DATA).renderHkjcInsights(),/暫未能讀取/);
});

test("HKJC 即場形勢 splits 場地偏差 into a 頭馬 card and a 上名 card; an analysed card shows at zero before results",()=>{
  const tally=(starts,w)=>({starts,w,top3:w[0]+w[1]+w[2],top4:w[0]+w[1]+w[2]+w[3]});
  const zero=tally(0,[0,0,0,0]);
  const bias=(inner)=>({draw:{inner,middle:zero,outer:zero},style:{front:inner,middle:zero,back:zero}});
  const raced={day:'2026-11-01',venue:'HV',scheduled:2,jockeys:[{name:'潘頓',...tally(2,[2,0,0,0]),rides:2}],trainers:[],combos:[],bias:bias(tally(6,[2,1,0,0])),races:[{race:1,placed:[]},{race:2,placed:[]}]};
  let api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,hkjc_insights:{status:'valid',latest_is_today:false,meetings:[raced]}});
  let html=api.renderHkjcInsights();
  const win=html.slice(html.indexOf('ins-bias--win'),html.indexOf('ins-bias--place'));const place=html.slice(html.indexOf('ins-bias--place'));
  // 2 of 2 winners from the inside → full win bar; 3 of the 6 places → half the place bar.
  assert.match(win,/ins-bar--win" title="頭馬"><i style="width:100%"/);assert.doesNotMatch(win,/ins-bar--place/);
  assert.match(place,/ins-bar--place" title="上名（冠亞季）"><i style="width:50%"/);assert.doesNotMatch(place,/ins-bar--win/);
  assert.match(place,/共 6 個位/);
  assert.doesNotMatch(html,/ins-days/); // one meeting only: no race-day switcher
  assert.match(html,/最旺騎師<\/span><strong>潘頓/);
  const tonight={day:'2026-11-04',venue:'HV',scheduled:9,jockeys:[{name:'布文',...zero,rides:7}],trainers:[{name:'方嘉柏',...zero,rides:5}],combos:[{name:['布文','方嘉柏'],...zero,rides:2}],bias:bias(zero),races:[]};
  api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,hkjc_insights:{status:'valid',latest_is_today:true,meetings:[tonight,raced]}});
  html=api.renderHkjcInsights();
  assert.match(html,/今日即場更新/);assert.match(html,/布文/);assert.match(html,/<b>0<\/b><small>\/ 9 場<\/small>/);
  assert.equal((html.match(/class="ins-chip"/g)||[]).length,9);
  // Nobody has a place yet, so no leader is named.
  assert.match(html,/ins-leader--empty"><span>最旺騎師<\/span><strong>—/);
  assert.doesNotMatch(html,/NaN|Infinity/);assert.match(html,/未有賽果/);
});

test("horse card shows the 預計跑法 label from the engine standard (Kelvin 2026-11-16)", () => {
  const { renderRunStyleOutlook } = loadTemplateFunctions();
  const html = renderRunStyleOutlook({
    label: "後上", consistency: "多變", hit_rate: 52.0, habit: 0.607, same: 2,
    runs: [{ date: "2026-10-19", frac: 0.583, style: "守中" }, { date: "2026-02-19", frac: 0.786, style: "後上" }],
  });
  assert.match(html, /預計跑法: <strong>後上<\/strong> · 多變/);
  assert.match(html, /平均第 61% 位置/);
  assert.match(html, /2026-10-19 第58%（守中）/);
  assert.match(html, /歷史命中 52\.0%/);
  assert.match(html, /同檔位×跑法組件共用引擎跑法分類標準/);
  assert.doesNotMatch(html, /null|undefined|NaN/);
  assert.equal(renderRunStyleOutlook(null), "");
});

// ROI page v2 (2026-11-05): seasons, one row per meeting, breakdowns from every bet.
function roiFixture() {
  const bet = (date, venue, race, horse, status, extra = {}) => ({
    date, venue, region: "hkjc", race_number: race, horse_number: horse, horse_name: `馬${horse}`,
    stake: 1, odds: 3, payout: status === "won" ? 3 : 0, net_profit: status === "won" ? 2 : -1, status, ...extra,
  });
  return {
    meetings: [], races: {}, consensus: {},
    roi: {
      bets: [
        // last season, imported rows already carry the race fields
        bet("2026-07-12", "Sha Tin", 1, 1, "won", { distance: "1200.0", race_class: "第三班（條件限制）", track_type: '草地, "C+3" 賽道', jockey: "潘頓", trainer: "蔡約翰" }),
        bet("2026-07-12", "Sha Tin", 2, 4, "lost", { distance: "1200.0", race_class: "第四班", track_type: '草地 - "C+3" 賽道', jockey: "潘頓", trainer: "蔡約翰" }),
        // this season, App rows: no race fields, the same meeting spelt two ways
        bet("2026-11-04", "HappyValley", 1, 7, "won"),
        bet("2026-11-04", "Happy Valley", 2, 3, "lost"),
      ],
      hkjc_race_meta: {
        "2026-11-04|happyvalley|1": { d: "1000", c: "C5", t: "草地 A", h: { 7: ["周俊樂", "沈集成"] } },
        "2026-11-04|happyvalley|2": { d: "1650", c: "第四班", t: "全天候", h: { 3: ["潘頓", "蔡約翰"] } },
      },
    },
  };
}

test("ROI seasons start on 1 August; HKJC July meetings belong to the season that is ending", () => {
  const { roiSeasonOf } = loadTemplateFunctions();
  assert.equal(roiSeasonOf("2026-07-12"), "2025/26");
  assert.equal(roiSeasonOf("2026-09-06"), "2026/27");
  assert.equal(roiSeasonOf("2027-01-01"), "2026/27");
});

test("ROI class and track names collapse every spelling into one row", () => {
  const { roiClassName, roiTrackName } = loadTemplateFunctions();
  assert.equal(roiClassName("第三班（條件限制）"), "第三班");
  assert.equal(roiClassName("C4"), "第四班");
  assert.equal(roiClassName("Group 1"), "一級賽");
  assert.equal(roiTrackName('草地, "C+3" 賽道'), "草地 C+3");
  assert.equal(roiTrackName('草地 - "C+3" 賽道'), "草地 C+3");
  assert.equal(roiTrackName("全天候跑道"), "全天候");
  assert.equal(roiTrackName("泥地"), "全天候");
});

test("ROI season filter keeps totals apart and 'all' still adds up", () => {
  const { getFilteredROI } = loadTemplateFunctions(roiFixture());
  const all = getFilteredROI(), now = getFilteredROI("2026/27"), last = getFilteredROI("2025/26");
  assert.equal(all.total_bets, 4);
  assert.equal(now.total_bets + last.total_bets, all.total_bets);
  assert.equal(Math.round((now.total_profit + last.total_profit) * 100), Math.round(all.total_profit * 100));
  // HappyValley and Happy Valley on the same night are one meeting row
  assert.equal(now.daily_breakdown.length, 1);
  assert.equal(now.daily_breakdown[0].bets, 2);
});

test("ROI breakdowns fill App bets from hkjc_race_meta and merge venue spellings", () => {
  const data = roiFixture();
  const { getFilteredROI, roiBreakdowns } = loadTemplateFunctions(data);
  const dims = Object.fromEntries(roiBreakdowns(getFilteredROI().bets).map(d => [d.key, d]));
  assert.equal(JSON.stringify(dims.venue.rows.map(r => r.name)), JSON.stringify(["沙田", "跑馬地"]));
  assert.equal(dims.venue.rows.find(r => r.name === "跑馬地").n, 2);
  assert.equal(dims.jockey.covered, 4);                          // App bets matched to a jockey
  assert.equal(dims.jockey.rows.find(r => r.name === "潘頓").n, 3);
  assert.equal(JSON.stringify(dims.race_class.rows.map(r => r.name)), JSON.stringify(["第三班", "第四班", "第五班"]));   // class order, not profit
  assert.equal(JSON.stringify(dims.track.rows.map(r => r.name)), JSON.stringify(["草地 A", "草地 C+3", "全天候"]));
});

test("ROI daily ledger: current season open, last season one summary row", () => {
  const { getFilteredROI, renderRoiSeasonLedger } = loadTemplateFunctions(roiFixture());
  const html = renderRoiSeasonLedger(getFilteredROI(), "2026/27", "2026/27");
  assert.match(html, /今季 2026\/27/);
  assert.match(html, /上季 2025\/26/);
  assert.match(html, /📆 2026年11月/);                              // original month bar, Chinese label
  assert.match(html, /badge--region-hkjc">跑馬地/);                  // one row per night, Chinese venue
  assert.equal((html.match(/>\+50%</g) || []).length >= 2, true);    // 11-04: +$2 −$1 on $2 → +50%, month bar and day row

  assert.match(html, /2026年11月/);                               // current season months shown
  assert.doesNotMatch(html, /2026年7月/);                          // last season collapsed
  assert.match(html, /aria-expanded="false"[^>]*onclick="toggleRoiSeason\('2025\/26'\)"/);
});

test("ROI jockey board shows the top five by profit, the rest behind 顯示全部", () => {
  const { renderRoiBoard } = loadTemplateFunctions();
  const row = (name, n, profit) => ({ name, n, wins: 1, profit, roi: Math.round(profit / n * 1000) / 10 });
  const d = { key: "jockey", title: "騎師", icon: "🏇", people: true, covered: 30, total: 30,
    rows: [row("甲", 6, -2), row("乙", 5, 4), row("丙", 4, 1), row("丁", 3, 3), row("戊", 7, 0.5), row("己", 3, -1), row("庚", 2, 9)] };
  const html = renderRoiBoard(d);
  const names = [...html.matchAll(/roi-board__name">([^<]+)</g)].map(m => m[1]);
  assert.equal(JSON.stringify(names), JSON.stringify(["乙", "丁", "丙", "戊", "己"]));   // ≥3 注，按淨利
  assert.doesNotMatch(html, /庚/);                                                    // 2 注唔入頭五
  assert.match(html, /顯示全部 7 位/);
});

test("HKJC horse card has no odds placeholder (no HKJC odds feed); AU still shows it", () => {
  const { renderHorseCard, setActiveRegionForTest } = loadTemplateFunctions();
  const horse = { horse_number: 10, horse_name: "電訊驕陽", final_grade: "A-" };
  setActiveRegionForTest("hkjc");
  assert.doesNotMatch(renderHorseCard(horse, 0, 1), /市場賠率未有資料/);
  setActiveRegionForTest("au");
  assert.match(renderHorseCard(horse, 0, 1), /市場賠率未有資料/);
});

test("decorative emoji become line icons; status and identity marks are left alone", () => {
  const html = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  const start = html.indexOf("const WC_EMOJI_ICON = {");
  const map = html.slice(start, html.indexOf("};", start));
  assert.ok(start > 0 && map.length > 0);
  // Marks that carry meaning (verdicts, medals, pending, pins) and identity marks
  // (sports, horses) must never be swapped for a generic glyph.
  for (const keep of ["✅", "❌", "⚠", "➖", "⏳", "⭐", "🥇", "🥈", "🥉", "🏀", "🎾", "🏇", "🐴"]) {
    assert.ok(!map.includes(`'${keep}'`), `${keep} must stay an emoji`);
  }
  // Every mapped emoji points at an icon that exists.
  const paths = html.slice(html.indexOf("const WC_ICON_PATHS = {"), start);
  for (const [, name] of map.matchAll(/: '([a-z]+)'/g)) {
    assert.ok(paths.includes(`  ${name}: '`), `icon ${name} is defined`);
  }
  // Text nodes only: attributes, handlers and the report parsers stay untouched.
  assert.match(html, /document\.createTreeWalker\(root, NodeFilter\.SHOW_TEXT\)/);
});

// 手機觸控目標（樣式第二批）：所有細掣嘅 44px 可撳範圍集中喺 Touch targets 一段。
const TOUCH_HTML = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
const TOUCH_BLOCK = (TOUCH_HTML.match(/\/\* ─── Touch targets[\s\S]*?\n@media \(max-width: 768px\) \{\n([\s\S]*?)\n\}\n/)?.[1] ?? "")
  .replace(/\/\*[\s\S]*?\*\//g, "");
const LEGACY_TOUCH_BLOCK = TOUCH_HTML.match(/@media \(pointer: coarse\), \(max-width: 768px\) \{\n([\s\S]*?)\n\}/)?.[1] ?? "";
const touchRule = (selector) => {
  const esc = selector.replace(/[.*+?^${}()|[\]\\>]/g, "\\$&");
  return [...(LEGACY_TOUCH_BLOCK + TOUCH_BLOCK).matchAll(/([^{}]+)\{([^}]*)\}/g)]
    .filter(([, sel]) => sel.split(",").map((s) => s.trim()).some((s) => new RegExp(`^${esc}$`).test(s)))
    .map(([, , body]) => body).join(";");
};
const px = (body, prop) => {
  const m = body.match(new RegExp(`(?:^|;|\\s)${prop}:\\s*(-?\\d+)px`));
  return m ? Number(m[1]) : null;
};

test("legacy touch pads retain their complete positioning", () => {
  function check(html) {
    const legacy = html.match(/@media \(pointer: coarse\), \(max-width: 768px\) \{\n([\s\S]*?)\n\}/)?.[1] ?? "";
    for (const cls of [".tl-chip", ".watch-btn", ".tl-past-toggle", ".bh-analysis"]) {
      const rules = [...legacy.matchAll(/([^{}]+)\{([^}]*)\}/g)];
      const body = (selector) => rules.filter(([, sel]) => sel.split(",").some(s => s.trim() === selector)).map(([, , value]) => value).join(";");
      assert.match(body(cls), /position:\s*relative/, cls);
      const pad = body(`${cls}::after`);
      for (const declaration of [/content:\s*""/, /position:\s*absolute/, /left:\s*0(?:;|$)/, /right:\s*0(?:;|$)/, /top:\s*50%/, /height:\s*44px/, /transform:\s*translateY\(-50%\)/]) assert.match(pad, declaration, cls);
    }
  }
  check(TOUCH_HTML);
  assert.throws(() => check(TOUCH_HTML.replace('left: 0; right: 0; top: 50%;', '')));
});

test("new touch rules are limited to phone width", () => {
  assert.ok(TOUCH_BLOCK, "新觸控規則必須限於 ≤768px");
  const legacy = TOUCH_HTML.match(/@media \(pointer: coarse\), \(max-width: 768px\) \{\n([\s\S]*?)\n\}/)?.[1] ?? "";
  assert.match(legacy, /\.tl-chip::after/);
  assert.doesNotMatch(legacy, /\.hkr__control select|\.wc-fold > summary|\.wc-pick > \.wc-pick__links/);
});

test("phone compact controls get a 44px tap area without a bigger drawing", () => {
  assert.ok(TOUCH_BLOCK, "搵唔到 Touch targets 一段");
  // 細掣：透明 ::after 墊（race 頁、時間線、精選、近仗連結）
  for (const cls of [".tl-chip", ".watch-btn", ".tl-past-toggle", ".bh-analysis", ".btn--sm", ".rrun__replay", ".rrun__link"]) {
    assert.match(touchRule(cls), /position: relative/, cls);
    const pad = touchRule(`${cls}::after`);
    assert.match(pad, /content: ""/, cls);
    for (const declaration of [/position:\s*absolute/, /left:\s*0(?:;|$)/, /right:\s*0(?:;|$)/, /top:\s*50%/, /transform:\s*translateY\(-50%\)/]) {
      assert.match(pad, declaration, cls);
    }
    assert.equal(px(pad, "height"), 44, cls);
  }
  // 場次列會橫向捲、剪走墊，所以粒掣本身 44px；其他地方唔准再寫細過 44 嘅 min-height。
  assert.equal(px(touchRule(".race-pill"), "min-height"), 44);
  const smallPill = [...TOUCH_HTML.matchAll(/\.race-pill\s*\{([^}]*)\}/g)]
    .map((m) => px(m[1], "min-height")).filter((h) => h !== null && h < 44);
  assert.deepEqual(smallPill, []);
  // 摺疊標題：summary（~22px）＋上 12＋下 10 ≥ 44
  const fold = touchRule(".wc-fold > summary::after");
  assert.match(fold, /content: ""/);
  assert.ok(22 + -px(fold, "top") + -px(fold, "bottom") >= 44);
  // 香港下拉：透明上下邊框加大 select 本身，負 margin 抵銷，膠囊高度唔變
  const select = touchRule(".hkr__control select");
  assert.match(select, /border-top: 10px solid transparent/);
  assert.match(select, /border-bottom: 10px solid transparent/);
  assert.match(select, /background-clip: padding-box/);
  assert.equal(px(select, "margin-top"), -10);
  assert.equal(px(select, "margin-bottom"), -10);
});

// Guard against later rules silently overriding the spacing and bleed fixes.
function assertNoLaterTouchOverrides(html) {
  const start = html.indexOf("/* ─── Touch targets");
  assert.ok(start >= 0);
  const later = html.slice(start).replace(/\/\*[\s\S]*?\*\//g, "");
  const rules = [...later.matchAll(/([^{}]+)\{([^{}]*)\}/g)];
  for (const [selector, properties] of [
    [".wc-pick > .wc-pick__links", /(?:^|;)\s*(?:gap|row-gap)\s*:/],
    [".tl-days", /(?:^|;)\s*(?:gap|row-gap)\s*:/],
    [".tl-filters", /(?:^|;)\s*(?:gap|row-gap)\s*:/],
    [".hkr__controls", /(?:^|;)\s*(?:gap|row-gap)\s*:/],
  ]) {
    const matching = rules.filter(([, sel, body]) => sel.split(",").some(s => s.trim().replace(/\s*>\s*/g, ">") === selector.replace(/\s*>\s*/g, ">")) && properties.test(body));
    assert.equal(matching.length, 1, `${selector} 間距可能被後續規則覆蓋`);
  }
  const bleed = html.match(/@media \(max-width: 480px\) \{\n  \.race-pills \{[^}]*\}/);
  assert.ok(bleed, "搵唔到場次列出血修正");
  const afterBleed = html.slice(bleed.index + bleed[0].length);
  assert.doesNotMatch(afterBleed, /\.race-pills\s*\{[^}]*(?:margin(?:-left|-right)?\s*:)/);
}

test("later rules do not override phone spacing and race switcher bleed", () => {
  assertNoLaterTouchOverrides(TOUCH_HTML);
  assert.throws(() => assertNoLaterTouchOverrides(TOUCH_HTML.replace("/* Floating controls */", ".wc-pick > .wc-pick__links { gap:6px; }\n/* Floating controls */")));
  assert.throws(() => assertNoLaterTouchOverrides(TOUCH_HTML.replace("/* Floating controls */", ".race-pills { margin:0 -12px; }\n/* Floating controls */")));
  assert.throws(() => assertNoLaterTouchOverrides(TOUCH_HTML.replace("/* Floating controls */", ".wc-pick>.wc-pick__links {gap:6px;}\n/* Floating controls */")));
  assert.throws(() => assertNoLaterTouchOverrides(TOUCH_HTML.replace("/* ─── Touch targets", ".race-pills {margin:0 -12px;}\n/* ─── Touch targets")));
});

test("touch pads never overlap the next row", () => {
  // 晶片 36px：行距 + 36 ≥ 44
  assert.ok(36 + px(touchRule(".tl-days"), "row-gap") >= 44);
  assert.ok(36 + px(touchRule(".tl-filters"), "row-gap") >= 44);
  // .btn--sm 約 25px
  assert.ok(25 + px(touchRule(".wc-pick > .wc-pick__links"), "row-gap") >= 44);
  // 下拉凸出膠囊 = 透明邊框 − 膠囊上 padding − 膠囊邊框 1px；兩行加埋唔可以大過行距
  const capsule = TOUCH_HTML.match(/\.hkr__control \{([^}]*)\}/)[1];
  const capsulePadTop = Number(capsule.match(/padding:(\d+)px/)[1]);
  const overhang = 10 - capsulePadTop - 1;
  assert.ok(px(touchRule(".hkr__controls"), "row-gap") >= overhang * 2);
});

test("touch targets keep Kelvin's small type: no font, weight or colour changes", () => {
  assert.doesNotMatch(TOUCH_BLOCK, /(?<![-\w])(?:font[\w-]*|color)\s*:/);
});

// I412 第三批：各旺財 32–40px 嘅掣，透明墊擴到 44px，掣本身唔郁。
const touchBlocks = (html) => {
  const strip = (s) => (s ?? "").replace(/\/\*[\s\S]*?\*\//g, "");
  const phone = strip(html.match(/\/\* ─── Touch targets[\s\S]*?\n@media \(max-width: 768px\) \{\n([\s\S]*?)\n\}\n/)?.[1]);
  const bet = strip(html.match(/\/\* 已投注細掣[\s\S]*?\*\/\n@media \(max-width: 640px\) \{\n([\s\S]*?)\n\}\n/)?.[1]);
  return { phone, bet };
};
const ruleIn = (block, selector) => [...block.matchAll(/([^{}]+)\{([^}]*)\}/g)]
  .filter(([, sel]) => sel.split(/,(?![^(]*\))/).map((s) => s.trim()).includes(selector))
  .map(([, , body]) => body).join(";");
const I412_STRIP = [".app-header__nav-capsule .nav-pill", ".app-header__refresh", ".wc-kelvin-nav", ".sports-tab",
  ":is(.sports-shell--nba,.sports-shell--tennis) .tab", ".sports-btn", ".roi-more", ".pf-seg",
  ".hkjc-insights .ins-tabs button", ".hkjc-insights .ins-pills button", ".hkjc-insights .ins-more"];
const I412_SQUARE = { ".roi-modal__close": [40, 0], ".back-to-top": [40, 1], ".pf-nav__btn": [36, 1], ".au-meet__pin": [36, 0] };
const I412_BET = [".bh-step--bet .bh-step-actions .bb", ".bh-step--bet .br"];
function checkI412(html) {
  const { phone, bet } = touchBlocks(html);
  assert.ok(phone && bet, "搵唔到 Touch targets ≤768／≤640 段");
  const strip = (block, cls) => {
    const pad = ruleIn(block, `${cls}::after`);
    assert.match(ruleIn(block, cls), /position: relative/, cls);
    for (const d of [/content: ""/, /position: absolute/, /left: 0;/, /right: 0;/, /top: 50%/, /transform: translateY\(-50%\)/]) assert.match(pad, d, cls);
    assert.equal(px(pad, "height"), 44, cls);
  };
  for (const cls of I412_STRIP) strip(phone, cls);
  for (const cls of I412_BET) strip(bet, cls);
  for (const [cls, [size, border]] of Object.entries(I412_SQUARE)) {
    const pad = ruleIn(phone, `${cls}::after`);
    assert.match(pad, /content: ""/, cls);
    assert.match(pad, /position: absolute/, cls);
    if (cls !== ".back-to-top") assert.match(ruleIn(phone, cls), /position: relative/, cls);
    assert.doesNotMatch(pad, /pointer-events\s*:\s*none/, cls);
    assert.ok(size - 2 * border - 2 * px(pad, "inset") >= 44, `${cls} 墊細過 44`);
  }
  // 返回頂部係 fixed：加 position: relative 會令佢跌落頁面入面。
  assert.equal(ruleIn(phone, ".back-to-top"), "");
  // 掣本身（唔係墊）唔准改字、顏色或者尺寸
  const drawing = /(?<![-\w])(?:font[\w-]*|color|(?:min-|max-)?(?:height|width)|padding(?:-[\w-]+)?|margin(?:-[\w-]+)?)\s*:/;
  for (const cls of [...I412_STRIP, ...Object.keys(I412_SQUARE)]) assert.doesNotMatch(ruleIn(phone, cls), drawing, cls);
  assert.doesNotMatch(bet.replace(/[^{}]*::after\s*\{[^}]*\}/g, ""), drawing);
}

test("I412 各旺財細掣喺手機有 44px 透明墊，畫面同字唔變", () => {
  checkI412(TOUCH_HTML);
  // 反例：漏咗墊、墊唔夠高、返回頂部被改 relative、偷偷放大字或者掣
  assert.throws(() => checkI412(TOUCH_HTML.replace(".roi-modal__close, .pf-nav__btn, .au-meet__pin { position: relative; }", ".roi-modal__close, .au-meet__pin { position: relative; }")));
  assert.throws(() => checkI412(TOUCH_HTML.replace(".pf-nav__btn::after { content: \"\"; position: absolute;", ".pf-nav__btn::after { pointer-events: none; content: \"\"; position: absolute;")));
  assert.throws(() => checkI412(TOUCH_HTML.replace(".roi-modal__close, .pf-nav__btn, .au-meet__pin { position: relative; }", ".roi-modal__close, .pf-nav__btn, .au-meet__pin { position: relative; padding-top: 20px; }")));
  assert.throws(() => checkI412(TOUCH_HTML.replace(", .pf-seg::after,", ",")));
  assert.throws(() => checkI412(TOUCH_HTML.replace(".pf-nav__btn::after { content: \"\"; position: absolute; inset: -5px; }", ".pf-nav__btn::after { content: \"\"; position: absolute; inset: -4px; }")));
  assert.throws(() => checkI412(TOUCH_HTML.replace(".roi-modal__close, .pf-nav__btn, .au-meet__pin { position: relative; }", ".roi-modal__close, .pf-nav__btn, .au-meet__pin, .back-to-top { position: relative; }")));
  assert.throws(() => checkI412(TOUCH_HTML.replace(".bh-step--bet .bh-step-actions .bb, .bh-step--bet .br { position: relative; }", ".bh-step--bet .bh-step-actions .bb, .bh-step--bet .br { position: relative; min-height: 44px; }")));
  assert.throws(() => checkI412(TOUCH_HTML.replace(".bh-step--bet .bh-step-actions .bb::after, .bh-step--bet .br::after {", ".bh-step--bet .br::after {")));
});

test("I412 墊唔會被分頁列剪走，亦唔會蓋過隔籬掣", () => {
  const css = fs.readFileSync(new URL("../frontend/src/index.css", import.meta.url), "utf8");
  const num = (text, re) => Number(text.match(re)?.[1]);
  // 有 overflow-x 嘅分頁列：墊凸出 (44 − 掣高)/2 唔可以大過列嘅 padding（同一個 selector 寫幾次就攞最尾嗰次）
  const last = (text, re) => Number([...text.matchAll(new RegExp(re.source, "g"))].at(-1)?.[1]);
  for (const [btn, tray] of [
    [/\.sports-tab \{[^}]*min-height: (\d+)px/, /\.sports-tabs \{[^}]*padding: (\d+)px/],
    [/\.sports-shell--tennis\) \.tab\{[^}]*min-height:(\d+)px/, /\.sports-shell--tennis\) \.tabs\{[^}]*padding:(\d+)px/],
    [/\.hkjc-insights \.ins-pills button\{[^}]*min-height:(\d+)px/, /\.hkjc-insights \.ins-pills\{[^}]*padding:(\d+)px/],
  ]) {
    const h = last(TOUCH_HTML, btn), pad = last(TOUCH_HTML, tray);
    assert.ok(h > 0 && pad > 0, String(btn));
    assert.ok((44 - h) / 2 <= pad, `${btn} 墊會被剪`);
  }
  // 已投注：≤640px 改賠率 36、名次 40，中間標題 margin 6 → 兩個墊啱啱貼住
  const gap = num(css, /\.bh-step--bet \.bh-step-heading \{[^}]*margin-bottom: (\d+)px/);
  const phone = css.match(/@media \(max-width: 640px\) \{\n  \.bh-step--bet \.bh-step-actions \.bb \{ min-height: (\d+)px; \}[\s\S]*?\.bh-step--bet \.br \{ height: (\d+)px/);
  assert.ok(phone, "index.css ≤640px 已投注高度搵唔到");
  assert.ok((44 - Number(phone[1])) / 2 + (44 - Number(phone[2])) / 2 <= gap, "≤640px 墊重疊");
  // 641–768px 係 26／30px：加墊會重疊，所以唔可以搬去 ≤768 段
  const sm = num(css, /\.bb\.bb--sm \{ min-height: (\d+)px/), br = num(css, /\.bh-step--bet \.br \{ width: auto; height: (\d+)px/);
  assert.ok((44 - sm) / 2 + (44 - br) / 2 > gap);
  assert.equal(ruleIn(touchBlocks(TOUCH_HTML).phone, ".bh-step--bet .br::after"), "");
});

test("race switcher bleed matches .app-main padding so 390px has no sideways overflow", () => {
  const css = fs.readFileSync(new URL("../frontend/src/index.css", import.meta.url), "utf8");
  const space = (name) => Number(css.match(new RegExp(`--space-${name}: (\\d+)px;`))[1]);
  // index.css ≤480px：.app-main { padding: var(--space-s) }
  const phone = css.match(/@media \(max-width: 480px\) \{[\s\S]*?\.app-main \{\s*padding: var\(--space-(\w+)\);/);
  assert.ok(phone, "index.css ≤480px .app-main padding 搵唔到");
  const pad = space(phone[1]);
  const rule = TOUCH_HTML.match(/@media \(max-width: 480px\) \{\n  \.race-pills \{([^}]*)\}/);
  assert.ok(rule, "≤480px 冇 .race-pills 出血規則（會用返 -12px，每邊多 4px）");
  assert.equal(px(rule[1], "margin-left"), -pad);
  assert.equal(px(rule[1], "margin-right"), -pad);
  assert.equal(px(rule[1], "padding-left"), pad);
});

test('NBA 大細盤精選 has its own tab and names bets the way Sportsbet lists them',()=>{
  const rec=(id,day,state,side,stat,actual)=>({id,day,event_name:'OKC @ POR',game_tag:'OKC_POR',start_time_utc:'2099-01-01T00:00:00Z',sportsbet_event_id:'11148389',odds:1.8,stake:1,tracking_kind:'featured',edge:0.0967,p_model:0.6179,p_fair:0.5213,state,legs:[{player:'Mikal Bridges',team:'NYK',market:'pts',stat,ou_line:9.5,side,price:1.8,state,actual}]});
  const api=nbaBeforeThreeLines({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],featured_inception_date:'2026-11-11',featured_records:[rec('a','2026-11-11','won','under','PTS',8),rec('b','2026-11-11','lost','over','3PM',1),rec('c','2026-11-12','pending','under','PTS',null)]}}}}});
  api.setSportsTabForTest('history');let html=api.renderSportsWorkspace('nba');
  assert.match(html,/⭐ 大細盤精選<\/button>/);assert.match(html,/今日精選表現/);assert.match(html,/完整紀錄 →/);
  assert.doesNotMatch(html,/賽前分析<\/button>|實際投注<\/button>/);
  api.setSportsTabForTest('featured');html=api.renderSportsWorkspace('nba');
  for(const text of ['累計精選表現','Mikal Bridges - Points','Under 9.5','Mikal Bridges - Made Threes','Over 9.5','前向測試進度','喺 Sportsbet 點搵','過往精選','https://www.sportsbet.com.au/betting/basketball-us/nba/okc-at-por-11148389'])assert.ok(html.includes(text),text);
  assert.doesNotMatch(html,/複製 market 名|data-copy=/);
  assert.doesNotMatch(html,/得分|細 9\.5/);
  assert.match(html,/—<small>\/ 150 注<\/small>/);      // missing v2 tracker is unknown
  assert.match(html,/−\$0\.20|-\$0\.20/);                // +0.80 − 1.00
});

test('NBA 精選 whose Sportsbet market was pulled shows as withdrawn and is not counted',()=>{
  const rec=(id,state,extra={})=>({id,day:'2026-11-17',event_name:'GSW @ NOP',game_tag:'GSW_NOP',start_time_utc:'2026-11-17T01:10:00Z',sportsbet_event_id:'11171052',odds:1.96,stake:1,tracking_kind:'featured',edge:0.08,p_model:0.56,p_fair:0.48,state,...extra,legs:[{player:'Herbert Jones',team:'NOP',market:'ast',stat:'AST',ou_line:1.5,side:'under',price:1.96,state,actual:state==='void'?'void':2}]});
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],featured_inception_date:'2026-11-11',featured_records:[rec('a','void',{void_reason:'market_withdrawn',withdrawn_at:'2026-11-17T06:30:00+11:00'}),rec('b','lost')]}}}}});
  api.setSportsTabForTest('featured');const html=api.renderSportsWorkspace('nba');
  assert.ok(html.includes('已收盤 · 不計'));assert.ok(html.includes('Sportsbet 開波前收咗呢個盤'));
  assert.match(html,/—<small>\/ 150 注<\/small>/);   // old settlements are not v2 progress
});

test('NBA 精選 D32: market pulled before tip but settled shows the note and the real result',()=>{
  const rec=(id,state,extra={})=>({id,day:'2026-11-17',event_name:'GSW @ NOP',game_tag:'GSW_NOP',start_time_utc:'2026-11-17T01:10:00Z',sportsbet_event_id:'11171052',odds:1.96,stake:1,tracking_kind:'featured',edge:0.08,p_model:0.56,p_fair:0.48,state,profit:state==='won'?0.96:-1,...extra,legs:[{player:'Herbert Jones',team:'NOP',market:'ast',stat:'AST',ou_line:1.5,side:'under',price:1.96,state,actual:state==='won'?1:2}]});
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],featured_inception_date:'2026-11-11',featured_records:[rec('a','won',{withdrawn_at:'2026-11-17T06:30:00+11:00',withdrawn_note:'開賽前已收盤，照計'}),rec('b','lost')]}}}}});
  api.setSportsTabForTest('featured');const html=api.renderSportsWorkspace('nba');
  assert.ok(html.includes('開賽前已收盤，照計'));assert.ok(html.includes('命中'));
  assert.ok(!html.includes('已收盤 · 不計'));assert.ok(!html.includes('舊口徑作廢紀錄'));
  assert.equal((html.match(/開賽前已收盤，照計/g)||[]).length,1);
});

test('NBA SGM leg expands into a plain-language reason built from the saved pricing inputs',()=>{
  const why={price:1.3,p_market:0.7692,p_s:0.68,p_c:0.7,p_final:0.69,p_l10_base_rate:0.8,hit_l5:0.8,cov:0.31,rule:'banker',opponent:'DEN',l10:[8,7,5,9,6,7,10,6,4,8],avg:7,median:7,minutes_l10:32.1,expect:{mu:7.3,minutes:31.9,per_minute:0.228,opponent_factor:1.0,games:12}};
  const leg=(player,extra)=>({player,team:'BKN',market:'reb',stat:'REB',line:6,side:'over',state:'pending',actual:null,...extra});
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',featured_records:[],records:[{id:'nba:x',day:'2099-01-01',event_name:'BKN @ DEN',game_tag:'BKN_DEN',start_time_utc:'2099-01-01T00:00:00Z',odds:2.4,stake:1,tracking_kind:'formal',model_probability:0.4,state:'pending',legs:[leg('Michael Porter Jr.',{why}),leg('Old Leg',{})]}]}}}}});
  const html=api.nbaRenderBets(api.nbaRecords(),'today');
  for(const text of ['點解揀 Michael Porter Jr. 籃板 6+？','預計上場分鐘','每分鐘籃板','對手修正（對 DEN）','<b>7.3</b><small>預計籃板</small>','預計高過條線 <b>1.3</b>','10 場有 <b>8</b> 場做到','冇價值優勢','✓ 近 10 場命中 80%','未有記錄分析數據','nbaToggleLeg(this)'])assert.ok(html.includes(text),text);
  assert.doesNotMatch(html,/點解揀 ▾/);assert.match(html,/leg-chevron/);
  assert.match(html,/籃板 6\+ · 預計 7\.3 <b class="edge-tag neg">edge −7\.9pp<\/b>/);   // 0.69 − 1/1.3
  assert.match(html,/模型 40% · 市場 41\.7% · <b class="edge-tag neg">edge −1\.7pp<\/b>/);  // SGM: 0.40 − 1/2.4
});

test("AU overlay is shown beside the dimension it belongs to (EXP-20261113-21)", () => {
  const { renderDimensionStrip } = loadTemplateFunctions();
  const html = renderDimensionStrip({
    dimension_details: [
      { name: "場地與地況適性", score: 74.4, weight_pct: 9.6, impact: 1.38, ranking_weighted: true },
      { name: "騎練訊號", score: 66.8, weight_pct: 84.2, impact: 5.69, ranking_weighted: true },
    ],
    score_overlays: {
      pure_7d_score: 82.56, ability_score: 87.2,
      overlays: [{ key: "wet_form", label: "濕地往績調整", dimension: "場地與地況適性", value: 4.64 }],
    },
  });
  assert.match(html, /dim-row__brief">合計 \+6\.02（維度 \+1\.38，濕地往績調整 \+4\.64）</);
  assert.doesNotMatch(html.split('data-dim="騎練訊號"')[1].split('class="dim-item ')[0], /濕地往績/);
});

test("AU overlay rows agree with the engine's own per-dimension totals (I394)", () => {
  const { renderDimensionStrip } = loadTemplateFunctions();
  const html = renderDimensionStrip({
    dimension_details: [
      { name: "騎練訊號", score: 56.8, coefficient: 0.8417, contribution: -2.75, ranking_weighted: true },
      { name: "近績穩定性", score: 63, coefficient: 0.3357, contribution: 1.01, ranking_weighted: true },
      { name: "檔位形勢", score: 62.2, ranking_weighted: false },
      { name: "賽績線", score: 100, ranking_weighted: false },
    ],
    score_overlays: {
      pure_7d_score: 58.26, ability_score: 63.47,
      overlays: [
        { key: "draw", label: "大場次檔位", dimension: "檔位形勢", value: 2.21 },
        { key: "trainer_residual", label: "練馬師剩餘表現", dimension: "騎練訊號", value: 3 },
      ],
    },
  });
  const row = name => html.split(`data-dim="${name}"`)[1].split('class="dim-item ')[0];
  // 引擎寫低嘅貢獻 −2.75，唔係由 56.8 分再乘返嘅 −2.69。
  assert.match(row("騎練訊號"), /合計 \+0\.25（維度 -2\.75，練馬師剩餘表現 \+3\.00）/);
  // 長說明唔可以返入右邊嗰格（手機會將維度名擠走）。
  assert.doesNotMatch(row("騎練訊號").match(/dim-row__meta">(.*?)<\/span>/)[1], /合計|剩餘/);
  assert.match(row("檔位形勢"), /大場次檔位 \+2\.21 直接計入總分/);
  assert.doesNotMatch(row("檔位形勢"), /不入排名/);
  assert.match(row("賽績線"), /參考 · 不入排名/);
  assert.match(html, /主要推力 <b>檔位形勢 \+2\.2</);
  assert.doesNotMatch(html, /主要拖累/);
  assert.match(html, /＝ 2維 58\.26/);
});

test('NBA 精選：今晚 21:00 已出 SGM 但精選 0 注，顯示冇好注，唔照出上一晚已結算嘅注',()=>{
  const sgm=(id,d)=>({id,day:d,event_name:'BOS @ NYK',game_tag:'BOS_NYK',stake:1,odds:2.5,state:'pending',legs:[{player:'A',stat:'PTS',line:20,state:'pending'}]});
  const ou=(id,d,state)=>({id,day:d,event_name:'OKC @ POR',game_tag:'OKC_POR',start_time_utc:'2000-01-01T00:00:00Z',odds:1.8,stake:1,tracking_kind:'featured',edge:0.05,p_model:0.6,p_fair:0.55,state,legs:[{player:'Old Pick Guy',team:'NYK',market:'pts',stat:'PTS',ou_line:9.5,side:'under',price:1.8,state,actual:state==='pending'?null:8}]});
  const load=extra=>nbaBeforeThreeLines({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[sgm('now','2099-01-02')],featured_records:[ou('o','2099-01-01','won'),...extra]}}}}});
  let api=load([]);api.showSport('nba');let html=api.renderSportsWorkspace('nba');
  assert.match(html,/2099-01-02：今晚冇好注/);assert.doesNotMatch(html,/Old Pick Guy/);assert.doesNotMatch(html,/暫未有精選/);
  api.setSportsTabForTest('featured');html=api.renderSportsWorkspace('nba');
  assert.match(html,/今晚冇好注/);assert.match(html,/過往精選/);              // the settled pick moves to history
  api=load([ou('p','2099-01-01','pending')]);api.showSport('nba');html=api.renderSportsWorkspace('nba');
  assert.match(html,/之前日子仲未結算/);                                     // unsettled older picks stay, labelled
  api=nbaBeforeThreeLines({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[sgm('now','2099-01-02')],featured_records:[ou('n','2099-01-02','pending')]}}}}});
  api.showSport('nba');assert.doesNotMatch(api.renderSportsWorkspace('nba'),/今晚冇好注/);
});

test('NBA main page is today only for SGM and 大細盤精選, the 精選 tab switches periods, and the pregame analysis is on the main page',()=>{
  const day=new Intl.DateTimeFormat('en-CA',{timeZone:'Australia/Sydney'}).format(new Date(NBA_OLD_LAYOUT_NOW));
  const old='2026-10-26';   // after the tracking start, before any current week
  const sgm=(id,d)=>({id,day:d,event_name:'BOS @ NYK',game_tag:'BOS_NYK',stake:1,odds:2.5,state:'won',legs:[{player:'A',stat:'PTS',line:20,state:'won',actual:25}]});
  const ou=(id,d)=>({id,day:d,event_name:'OKC @ POR',game_tag:'OKC_POR',start_time_utc:'2000-01-01T00:00:00Z',odds:1.8,stake:1,tracking_kind:'featured',edge:0.05,p_model:0.6,p_fair:0.55,state:'won',legs:[{player:'Mikal Bridges',team:'NYK',market:'pts',stat:'PTS',ou_line:9.5,side:'under',price:1.8,state:'won',actual:8}]});
  const api=nbaBeforeThreeLines({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{latest_analysis:{event_date:day,coverage:{analysed_games:1,review_candidates:2},games:[{event_name:'BKN @ CLE',status:'analysed'}]},tracking:{status:'valid',records:[sgm('now',day),sgm('old',old)],featured_records:[ou('n',day),ou('o',old)]}}}}});
  api.showSport('nba');
  let html=api.renderSportsWorkspace('nba');
  assert.match(html,/今日投注表現/);assert.match(html,/今日精選表現/);
  assert.doesNotMatch(html,/setNbaPeriod|dashboard-chart/);              // no period buttons, no curve on the main page
  assert.match(html,/id="nba-pregame"/);assert.match(html,/onclick="nbaOpenPregame\(\)"/);assert.match(html,/2 個 SGM 候選/);
  api.setNbaPeriod('today','all');assert.match(api.renderSportsWorkspace('nba'),/今日投注表現/);   // the main page ignores a period
  api.setSportsTabForTest('featured');html=api.renderSportsWorkspace('nba');
  for(const period of ['day','week','month','all']) assert.ok(html.includes("setNbaPeriod('featured','"+period+"')"),period);
  assert.match(html,/累計精選表現/);assert.match(html,/2<small>注<\/small>/);
  api.setNbaPeriod('featured','day');assert.match(api.renderSportsWorkspace('nba'),/今日精選表現/);
  api.setSportsTab('roi');assert.equal(api.getSportsTabForTest(),'history');
  api.setSportsTab('bets');assert.equal(api.getSportsTabForTest(),'history');
});

test("HKJC 維度計法 line does not swallow the sub-score boxes (936f3d9b format)", () => {
  const { renderDimensionBody } = loadTemplateFunctions();
  const content = [
    "- **評分構成:** 騎師分 83.0 x 55%、練馬師分 67.0 x 45%",
    "  - **維度計法:** 分項加權 ＝ 原始 75.8（顯示尺 92.5）；佔綜合分 23.6%，貢獻 0.2362 ×（75.8 − 60）＝ +3.73 分",
    "    - 騎師分 83 ← 潘頓兩季832仗：勝率21%、上名率49%",
    "    - 練馬師分 67 ← 呂健威兩季加權269仗：勝率10%、上名率34%",
    "    - 騎師同程（騎師分）+3.0 ← 潘頓於1200米往績551仗：勝率24.3%、上名率52.1%",
    "  - **判讀:** 潘頓（強）配呂健威（強） → 93分，加分位。",
  ].join("\n");
  const html = renderDimensionBody(content, "騎練訊號");
  assert.match(html, /dim-sub__name">騎師分/);
  assert.match(html, /dim-sub__name">練馬師分/);
  assert.match(html, /對綜合分<\/span>分項加權/);
  assert.doesNotMatch(html, /dim-sub__name">維度計法/);
});

test("HKJC tag chips are never folded into +N (Kelvin 2026-11-16)", () => {
  const src = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  const m = src.match(/const TAG_LIMIT = \{([^}]*)\}/);
  assert.ok(m, "TAG_LIMIT defined");
  assert.doesNotMatch(m[1], /\d/, "no numeric cap on tag chips");
});


test("HKJC 情境：利放頭 reorders the scenario ranking but not the official rank (Kelvin 2026-11-17)", () => {
  const { hkjcScenarioRows, HKJC_SCENARIO, renderHkjcRanking, HKJC_RANKING_CACHE } = loadTemplateFunctions();
  const sc = { pp_to_display: 0.87, style: { 放頭: { 放頭: 10, 守中: 0, 後上: -10 } }, draw: { 利內欄: { 內檔: 10, 中檔: 0, 外檔: -10 } }, inrace: { shrink: 0.2, cap_pp: 3, min_starts: 8 } };
  const analysis = { race_number: 3, race_summary: { battlefield: { scenario: sc, date: "2026-11-18", venue: "跑馬地" } } };
  const horses = [
    { horse_number: 8, horse_name: "甲", ability_score: 80, barrier: 12, run_style_outlook: { label: "後上", consistency: "多變" }, analysis_summary: { tags: { good: [{ label: "內檔優勢", scored: true, impact: 1.2 }] } } },
    { horse_number: 1, horse_name: "乙", ability_score: 75, barrier: 2, run_style_outlook: { label: "放頭", consistency: "穩定" }, market_win_odds: 3.5, market_place_odds: 1.5, market_odds_captured_at: "2026-11-18T19:30:00+08:00", analysis_summary: { tags: {} } },
  ];
  HKJC_SCENARIO.style = "default"; HKJC_SCENARIO.draw = "default";
  let out = hkjcScenarioRows(horses, analysis);
  assert.equal(out.scenario, false);
  assert.deepEqual(out.rows.map(r => r.h.horse_number), [8, 1]);
  HKJC_SCENARIO.style = "放頭";
  out = hkjcScenarioRows(horses, analysis);
  assert.equal(out.scenario, true);
  assert.deepEqual(out.rows.map(r => r.h.horse_number), [1, 8]);          // 75+8.7 > 80−8.7
  assert.deepEqual(out.rows.map(r => r.rank), [2, 1]);                    // 正式排名唔變
  HKJC_RANKING_CACHE["3-x"] = { horses, analysis };
  const html = renderHkjcRanking("3-x");
  assert.match(html, /▲1<\/small><small class="hkm-official">正式2/);                                  // 情境升跌＋正式排名
  assert.match(html, /獨 3.5 · 位 1.5/);
  assert.match(html, /HKJC 官方投注網，截至 19:30/);
  assert.match(html, /加分位/);                                    // 標籤全部顯示（同馬匹卡 renderTagChips）
  assert.match(html, /內檔優勢/);
  assert.match(html, /12檔（外） · 後上（多變）/);                     // 檔位跑法做灰字
  assert.doesNotMatch(html, /資料不足/);
  assert.doesNotMatch(html, /undefined|NaN/);
  HKJC_SCENARIO.style = "default";
});

test("HKJC 情境 banner follows measured magnitudes from the engine (EXP-20261119-10)", () => {
  const { HKJC_SCENARIO, renderHkjcRanking, HKJC_RANKING_CACHE } = loadTemplateFunctions();
  const sc = { pp_to_display: 0.87, style: { 放頭: { 放頭: 2, 守中: 0, 後上: -2 } }, draw: { 利內欄: { 內檔: 3, 中檔: 0, 外檔: -3 } },
               inrace: { shrink: 0.2, cap_pp: 2, min_starts: 8 }, full_pp: { style: 2, draw: 3 } };
  const analysis = { race_number: 4, race_summary: { battlefield: { scenario: sc, date: "2026-11-18", venue: "跑馬地" } } };
  const horses = [{ horse_number: 1, horse_name: "乙", ability_score: 75, barrier: 2, run_style_outlook: { label: "放頭", consistency: "穩定" }, analysis_summary: { tags: {} } },
                  { horse_number: 2, horse_name: "丙", ability_score: 70, barrier: 11, run_style_outlook: { label: "後上", consistency: "穩定" }, analysis_summary: { tags: {} } }];
  HKJC_RANKING_CACHE["4-x"] = { horses, analysis };
  HKJC_SCENARIO.style = "inrace"; HKJC_SCENARIO.draw = "利內欄";
  const html = renderHkjcRanking("4-x");
  assert.match(html, /跑法約 ±2pp（約 1\.7 分）、檔位約 ±3pp（約 2\.6 分）/);
  assert.match(html, /上限 ±2pp/);
  assert.match(html, /即場（只作參考）/);                           // EXP-20261120-03：同日偏差唔延續，只作參考
  assert.match(html, /唔係預測/);
  assert.doesNotMatch(html, /\+10pp|undefined|NaN/);
  HKJC_SCENARIO.style = "default"; HKJC_SCENARIO.draw = "default";
});

test("Ranking chances follow the race snapshot flags, never a late-scratched or stale field", () => {
  const { renderHkjcRanking, HKJC_RANKING_CACHE } = loadTemplateFunctions();
  const make = () => [1, 2, 3].map(n => ({ horse_number: n, horse_name: `馬${n}`, rank: n, ability_score: 80 - n, analysis_summary: { tags: {} },
    model_probability: { win: [.5, .3, .2][n - 1], places_paid: 3, place: [.8, .6, .4][n - 1], field_n: 3 } }));
  const au = make(), auRace = { race_number: 1, win_covers_field: true, horses: au };
  HKJC_RANKING_CACHE["snap-au"] = { horses: au, analysis: auRace, region: "au" };
  assert.match(renderHkjcRanking("snap-au"), /獨贏率 50\.0%[\s\S]*入位率 80\.0%/);
  assert.match(renderHkjcRanking("snap-au"), /原有模型估計/);
  auRace.model_blend = { applied: true };
  assert.match(renderHkjcRanking("snap-au"), /正式排名（已合併試驗模型）估計/);
  delete auRace.model_blend;
  auRace.late_scratched = ["1"]; delete auRace.win_covers_field;      // 臨場退出未重評：後端唔再標覆蓋
  assert.doesNotMatch(renderHkjcRanking("snap-au"), /獨贏率|入位率/);
  auRace.win_covers_field = true;                                     // 就算標記仲喺度，退出嗰匹都唔出
  assert.doesNotMatch(renderHkjcRanking("snap-au"), /獨贏率 50\.0%/);
  const hk = make(), hkRace = { race_number: 2, win_covers_field: true, horses: hk, score_version: { sha256: "a".repeat(64), blend_applied: false } };
  HKJC_RANKING_CACHE["snap-hk"] = { horses: hk, analysis: hkRace, region: "hkjc" };
  const engine = renderHkjcRanking("snap-hk");
  assert.match(engine, /正式排名（原有模型）/); assert.doesNotMatch(engine, /已合併試驗模型/);   // 混合冇套用就唔聲稱合併
  hkRace.score_version.blend_applied = true;
  assert.match(renderHkjcRanking("snap-hk"), /正式排名（已合併試驗模型）/);
});

test("HKJC 全場重點 shows horse number and name, grouped rows (Kelvin 2026-11-17)", () => {
  const { renderHkjcRaceSummary } = loadTemplateFunctions();
  const html = renderHkjcRaceSummary({ items: [
    { kind: "top", title: "首選", horses: [{ no: "1", name: "禾道威" }], text: "拋離第二名 18.4 分", sub: "呢類場次歷史上首選上名約 58%" },
    { kind: "reasons", title: "首選理由", horses: [{ no: "1", name: "禾道威" }], good: ["近績好"], bad: ["大幅增程"] },
    { kind: "draw", title: "檔位形勢", text: "內檔上名率 35%，外檔只有 18%", sub: "今場內檔", horses: [{ no: "3", name: "甲", draw: "3" }] },
    { kind: "factor", title: "上仗走外疊冇遮擋", tone: "good", horses: [{ no: "10", name: "乙" }] },
  ] });
  assert.match(html, /📝 全場重點/);
  assert.match(html, /<b[^>]*>1<\/b>禾道威/);
  assert.match(html, /＋ 近績好/);
  assert.match(html, /－ 大幅增程/);
  assert.match(html, /<b[^>]*>3<\/b>甲<small[^>]*>3檔/);
  assert.match(html, /上仗走外疊冇遮擋（加分）/);
  assert.doesNotMatch(html, /undefined|NaN/);
  assert.equal(renderHkjcRaceSummary({ items: [] }), "");
});

test("HKJC 狀態與穩定性：近績分＋上名／大敗紀錄分合成一個「近績」格（Kelvin 2026-11-18，純顯示）", () => {
  const { renderDimensionBody } = loadTemplateFunctions();
  const content = [
    "- **評分構成:** 近績分 71.0 x 56%、上名／大敗紀錄分 68.4 x 44%",
    "  - **維度計法:** 分項加權 ＝ 原始 69.9（顯示尺 71.7）；佔綜合分 24.5%，貢獻 0.2451 ×（69.9 − 60）＝ +2.42 分",
    "    - 近績分 71 ← 近6仗名次 2-5-7-3-2-4；3次前三",
    "      · 計法：名次分：1名100、2名85 ＝ 71.1",
    "    - 上名／大敗紀錄分 68 ← 近6仗有3次前三、0次八名或以後。",
    "      · 計法：58 ＋ 18 × 跑近前列比例 0.74 ＝ 68.4",
    "  - **判讀:** 近三仗轉差 → 72分，加分位。",
    "  - **數據:**",
    "    - 近6場數據:",
    "      - 第1仗(08/11/2026 第五班): 2名 1",
  ].join("\n");
  const html = renderDimensionBody(content, "狀態與穩定性");
  assert.equal((html.match(/class="dim-sub[ "]/g) || []).length, 1, "one box");
  assert.match(html, /dim-sub dim-sub--wide/, "佔全行");
  assert.match(html, /dim-sub__name">近績</);
  assert.match(html, /dim-part__name">近績分<\/span>\s*<span class="dim-part__share">佔 56%/);
  assert.match(html, /dim-part__name">上名／大敗紀錄分<\/span>\s*<span class="dim-part__share">佔 44%/);
  assert.match(html, /68\.4/, "consistency workings kept");
  // 計法收埋喺「計法」掣（Kelvin 2026-11-18「好難讀」），內容照留、前綴「· 計法：」唔重覆
  assert.equal((html.match(/<details class="dim-calc"><summary>計法<\/summary>/g) || []).length, 2);
  assert.match(html, /dim-calc[\s\S]*?<div class="dim-note">58 ＋ 18 × 跑近前列比例/);
  // 其他維度唔受影響
  const other = renderDimensionBody(content, "騎練訊號");
  assert.equal((other.match(/class="dim-sub"/g) || []).length, 2);
});

test("HKJC 近績格逐仗詳情：能量、評述、重播連結，取代舊近6場細表（Kelvin 2026-11-18）", () => {
  const { renderDimensionBody, RECENT_RUNS_BY_CARD } = loadTemplateFunctions();
  RECENT_RUNS_BY_CARD.set("card-x", [{
    date: "08/11/2026", days: "20", venue: '沙田 "C+3" 1800 好', class: "5", rating: 40, draw: "14",
    weight: "135", body_weight: "1213", jockey: "潘頓", trainer: "大衛希斯", placing: "2 / 14", margin: "1",
    energy: "92", odds: 3.8, positions: "10 10 12 11 2", finish_time: "1.49.81", gear: "CP/TT",
    sectionals: "14.46, 22.79, 24.68, 24.11, 23.77", std_sections: [13.95, 22.4, 23.65, 24.05, 24.2], comment: "慢步速(-)(2W4W) 自大外檔出閘普通", incident: "早段搶口，接近一千米處時收慢避開「觀萬物」。",
    replay_url: "https://racing.hkjc.com/contentAsset/videoplayer_v4/video-player-iframe_v4.html?type=replay-full&date=20261108&no=01",
  }]);
  const content = [
    "- **評分構成:** 近績分 71.0 x 56%、上名／大敗紀錄分 68.4 x 44%",
    "  - **維度計法:** 分項加權 ＝ 原始 69.9",
    "    - 近績分 71 ← 近6仗名次 2-5-7-3-2-4",
    "    - 上名／大敗紀錄分 68 ← 近6仗有3次前三",
    "  - **數據:**",
    "    - 近6場數據:",
    "      - 第1仗(08/11/2026 第五班): 2名 1",
  ].join("\n");
  const html = renderDimensionBody(content, "狀態與穩定性", "card-x");
  assert.match(html, /近1仗詳情/);
  assert.match(html, /能量<\/em>92/);
  assert.match(html, /rrun__comment"><em>走勢評述<\/em>慢步速\(-\)\(2W4W\)/);
  assert.match(html, /rrun__incident"[^>]*><em>賽後報告<\/em>早段搶口/);
  assert.match(html, /rrun__split--slow" title="馬會標準 13\.95 秒，慢 0\.51 秒">14\.46<small>\+0\.51/);
  assert.match(html, /rrun__split--fast" title="馬會標準 24\.20 秒，快 0\.43 秒">23\.77<small>−0\.43/);
  assert.match(html, /date=20261108&amp;no=01[^>]*>▶ 重播/);
  assert.doesNotMatch(html, /kv-group__title">近6場數據|近6場數據<\/div>/, "舊細表唔再重覆");
  // 冇逐仗資料（舊場次）就照出舊細表
  const old = renderDimensionBody(content, "狀態與穩定性", "card-none");
  assert.doesNotMatch(old, /rrun-list/);
  assert.match(old, /近6場數據/);
});

test("晨操格退出排名：冇假分數，顯示晨操類型 (Kelvin 2026-11-20)", () => {
  const { renderHorseCard } = loadTemplateFunctions();
  const html = renderHorseCard({
    horse_number: 3, horse_name: "通情達理", raw_text: "#### 📝 重點\n**第2／12｜86.5 A+**",
    dimension_details: [
      { name: "狀態與穩定性", score: 88.5, weight_pct: 24.5, impact: 8.1, ranking_weighted: true, symbol: "✅✅" },
      { name: "晨操狀態", score: null, verdict: "操練少＋試閘2次", ranking_weighted: false, symbol: null },
    ],
  }, 1, {}, null);
  assert.match(html, /data-dim="晨操狀態"[\s\S]*?dim-row__score[^>]*>—<[\s\S]*?退出排名 · 只作參考[\s\S]*?操練少＋試閘2次/);
  assert.doesNotMatch(html, /56\.1/);
});

test("9維排名矩陣 drops the verdict, keeps a one-liner under each bar, and opens each dimension in place (Kelvin 2026-11-18)", () => {
  const { renderHorseCard } = loadTemplateFunctions();
  const raw = [
    "#### 🧮 9D 評分矩陣逐項拆解",
    "##### 騎練訊號：`86.3分`　✅✅ 極強",
    "- **Python 判讀:** 潘頓配大衛希斯",
    "##### 晨操狀態（只作參考，未入分）",
    "- **Python 判讀:** 晨操放緩",
    "#### 📝 重點",
    "**第1／12｜87.6 A+**",
  ].join("\n");
  const html = renderHorseCard({
    horse_number: 1, horse_name: "禾道威", raw_text: raw,
    dimension_details: [
      { name: "騎練訊號", score: 86.3, weight_pct: 33, impact: 4.1, ranking_weighted: true, symbol: "✅✅" },
      { name: "晨操狀態", score: 56.1, ranking_weighted: false, symbol: "➖" },
    ],
    analysis_summary: {
      dims: [{ key: "trainer_signal", label: "騎練訊號", text: "潘頓（強）配大衛希斯（有支持）" },
             { key: "trackwork", label: "晨操狀態", text: "近21日快操3課；操練放緩" }],
      verdict: { text: "模型首選，拋離第二名 18.4 分。", good: ["近績好"], bad: ["大幅增程"], ref: "首選歷史上名約 58%" },
    },
  }, 1, {}, null);
  // 總評唔再顯示（Kelvin 2026-11-24：「pretty useless」）
  assert.doesNotMatch(html, /strip-verdict/);
  assert.match(html, /dim-row__brief">潘頓（強）配大衛希斯（有支持）/);
  assert.match(html, /data-dim="騎練訊號"[^>]*onclick="toggleDimRow\(/);
  assert.match(html, /dim-row__tone--up">極強/);
  // The horse-card track rule must not force reference text into a 6px bar.
  assert.match(fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8"), /\.horse-card \.dim-row__track--ref\s*\{[^}]*height:\s*auto/);
  // reference dimension is a row too (no bar), and opens the same way
  assert.match(html, /data-dim="晨操狀態"[\s\S]*?參考 · 不入排名[\s\S]*?近21日快操3課/);
  // 有總評就冇「完整分析」掣同面板（Kelvin 2026-11-18：重點同總評重覆）
  assert.doesNotMatch(html, /horse-card__expand-btn/);
  assert.doesNotMatch(html, /class="analysis-detail"/);
});

test('NBA 大細盤精選 tab shows the v2 paper arm beside v1 over the same window, never as a bet',()=>{
  const v1=(id,day,state,side)=>({id,day,event_name:'OKC @ POR',game_tag:'OKC_POR',start_time_utc:'2099-01-01T00:00:00Z',odds:1.8,stake:1,tracking_kind:'featured',edge:0.05,p_model:0.6,p_fair:0.55,state,legs:[{player:'P',team:'OKC',market:'pts',stat:'PTS',ou_line:9.5,side,price:1.8,state,actual:8}]});
  const v2=(day,state,side)=>({day,id:day+'|X',game_tag:'OKC_POR',player:'Mikal Bridges',stat:'PTS',ou_line:14.5,side,odds:2.0,state,profit:state==='won'?1:-1});
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],featured_records:[v1('old','2026-11-15','won','under'),v1('a','2026-11-21','won','under'),v1('b','2026-11-21','lost','under')],featured_v2:{status:'valid',experiment:'EXP-20261120-60',start:'2026-11-21',records:[v2('2026-11-21','won','over'),v2('2026-11-21','lost','under')]}}}}}});
  api.setSportsTabForTest('featured');const html=api.renderSportsWorkspace('nba');
  for(const text of ['紙上對照：精選 v2','未發佈 · 唔好跟 · 唔入 ROI','v1（現行）','v2（紙上）','Mikal Bridges - Points Over 14.5 @2.00 ✓','EXP-20261120-60'])assert.ok(html.includes(text),text);
  assert.match(html,/v1（現行）<\/th><td>2<\/td>/);   // the 11-15 v1 pick is before the shared window
  assert.match(html,/<td>1 \/ 1<\/td>/);              // v2: one over, one under
  api.setSportsTabForTest('history');assert.doesNotMatch(api.renderSportsWorkspace('nba'),/紙上對照：精選 v2/);
});


test('NBA calibration paper panel handles data, empty, unavailable and interruption',()=>{
  const render=r=>{const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],featured_records:[],recal_forward:r}}}}});api.setSportsTabForTest('featured');return api.renderSportsWorkspace('nba');};
  const base={status:'valid',start:'2026-11-25',experiment:'EXP-20261124-61',progress:{days:3,flagged_legs:1200}};
  const html=render({...base,calibration:[{bucket:[0.2,0.4],n:42,actual:0.31,p_final:0.3,rw:0.32,mkt:0.33}],running_delta:-0.0012,running_ci95:[-0.002,0.0001]});
  for(const text of ['模型校準（紙上 · 未入分）','3/14 日、1,200/10,000 腿','20.0%–40.0%','31.0%','-0.0012 [-0.0020, +0.0001]','未夠數，唔係判決'])assert.ok(html.includes(text),text);
  assert.doesNotMatch(render(base),/目前 log-loss 差|機率段/);
  assert.doesNotMatch(render({status:'unavailable'}),/模型校準（紙上/);
  assert.match(render({...base,interrupted:'2026-12-10<script>'}),/2026-12-10&lt;script&gt; 換咗模型/);
});

test('featured CLV displays close, line movement, pending and notice',()=>{
  const rec=(id,clv)=>({id,day:'2026-11-24',event_name:'A @ B',game_tag:'A_B',start_time_utc:'2099-01-01T00:00:00Z',odds:1.8,stake:1,edge:0.05,p_model:0.6,p_fair:0.5,state:'pending',clv,legs:[{player:'P',market:'pts',stat:'PTS',ou_line:20.5,side:'under',price:1.8,state:'pending'}]});
  const tracking={status:'valid',records:[],featured_records:[rec('a',{status:'same_line',pp:1.2,fair_pick:0.5,fair_close:0.512}),rec('b',{status:'line_moved',close_line:21.5,our_way:true}),rec('c',{status:'pending'})],featured_clv:{n:1,mean_pp:1.2,our_way:1,against:0}};
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking}}}});
  api.setSportsTabForTest('featured');const html=api.renderSportsWorkspace('nba');
  assert.match(html,/收市 \+1\.2pp/);assert.match(html,/收市線 20\.5→21\.5（順）/);
  assert.match(html,/收市價：開波後先有/);assert.match(html,/收市價對照（CLV）/);
});

test('NBA Ladbrokes paper section reuses the SGM card with a Ladbrokes link', () => {
  const eid='bf6c9e52-e4d1-418a-8951-7d92f4df3d24';
  const base={day:'2026-12-04',event_name:'WAS @ MIA',ladbrokes_event_name:'Miami Heat vs Washington Wizards',stake:1,book:'ladbrokes',tracking_kind:'formal',ladbrokes_event_id:eid};
  const won={...base,id:'nba:2026-12-04:WAS_MIA:ladbrokes_sgm',game_tag:'WAS_MIA',odds:2.5,model_probability:.5,state:'won',profit:1.5,start_time_utc:'2026-12-04T00:40:00Z',legs:[{player:'Bam Adebayo',team:'MIA',market:'pts',stat:'PTS',line:20,lb_price:1.6,sb_price:1.5,p_final:0.65,why:{price:1.5,p_market:0.6667,p_final:0.70},state:'won',actual:25}]};
  const open={...base,id:'nba:2026-12-04:CHI_CLE:ladbrokes_sgm',game_tag:'CHI_CLE',odds:2.2,state:'pending',profit:null,start_time_utc:'2999-01-01T00:00:00Z',sb_combo_sb_odds:2.1,legs:[{player:'Darius Garland',team:'CLE',market:'ast',stat:'AST',line:6,lb_price:null,sb_price:1.45,why:{price:1.45,p_market:0.69,p_final:0.7},state:'pending',actual:null}]};
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],featured_records:[],ladbrokes_records:[won,open]}}}}});
  const html=api.renderSportsWorkspace('nba');
  assert.match(html,/Ladbrokes SGM（紙上追蹤）/);
  assert.match(html,/Ladbrokes 組合/);
  assert.match(html,/class="bet-record bet-record--won"/);
  assert.match(html,/LB 1\.60 <b class="edge-tag pos">edge \+2\.5pp<\/b>/);
  assert.match(html,/模型聯合機率 vs Ladbrokes 報價[^>]*>模型 50% · 市場 40% · <b class="edge-tag pos">edge \+10pp/);
  assert.match(html,/edge —/);
  assert.match(html,/累計 1 注 · 中 1/);
  assert.match(html,new RegExp('ladbrokes\\.com\\.au/sports/basketball/usa/nba/miami-heat-vs-washington-wizards/'+eid+'#same-game-multi'));
  const lbCards=[...html.matchAll(/<article class="bet-record bet-record--[^]*?<\/article>/g)].map(m=>m[0]);
  assert.equal(lbCards.length,2);
  for (const card of lbCards) assert.doesNotMatch(card,/Sportsbet| · SB 1\.50/);
  const missingPriceCard=lbCards.find(card=>card.includes("Darius Garland"));
  assert.match(missingPriceCard,/ · LB — edge —/);
  assert.match(missingPriceCard,/leg-why-final">—<\/b>/);
  const wonCard=lbCards.find(card=>card.includes('Bam Adebayo'));
  assert.match(wonCard,/leg-why-final">65%<\/b>/);
  assert.doesNotMatch(wonCard,/模型預期值係負數/);
  assert.doesNotMatch(html,/title="[^"]*Sportsbet[^"]*">同一個模型/);
  const noProbability={...won,legs:[{...won.legs[0],p_final:null}]};
  const apiMissing=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],featured_records:[],ladbrokes_records:[noProbability]}}}}});
  assert.match(apiMissing.renderSportsWorkspace('nba'),/ · LB 1\.60 edge —/);
  assert.doesNotMatch(html,/sportsbet\.com\.au\/betting\/basketball-us\/nba\/chi-at-cle/);   // Ladbrokes 卡唔出 Sportsbet 掣
});

test('NBA Ladbrokes section shows daily NO_BET analysis notice when newer day has 0 BETs or mixed BET/NO_BET', () => {
  const eid='bf6c9e52-e4d1-418a-8951-7d92f4df3d24';
  const won={day:'2026-12-04',event_name:'WAS @ MIA',ladbrokes_event_name:'Miami Heat vs Washington Wizards',stake:1,book:'ladbrokes',tracking_kind:'formal',ladbrokes_event_id:eid,id:'nba:2026-12-04:WAS_MIA:ladbrokes_sgm',game_tag:'WAS_MIA',odds:2.5,state:'won',profit:1.5,start_time_utc:'2026-12-04T00:40:00Z',legs:[{player:'Bam Adebayo',team:'MIA',market:'pts',stat:'PTS',line:20,lb_price:1.6,sb_price:1.5,p_final:0.65,state:'won',actual:25}]};
  const actNewer=[
    {id:'nba:2026-12-05:PHI_ATL:ladbrokes_sgm',day:'2026-12-05',game_tag:'PHI_ATL',event_name:'PHI @ ATL',decision:'NO_BET',no_bet_reason:'quote_under_2',odds:1.89},
    {id:'nba:2026-12-05:SAS_DAL:ladbrokes_sgm',day:'2026-12-05',game_tag:'SAS_DAL',event_name:'SAS @ DAL',decision:'NO_BET',no_bet_reason:'quote_under_2',odds:1.97},
  ];
  const api1=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],featured_records:[],ladbrokes_records:[won],ladbrokes_activity:actNewer}}}}});
  const html1=api1.renderSportsWorkspace('nba');
  assert.match(html1,/最新分析（2026-12-05）：已分析 2 場（2 場取得組合報價），全部 NO_BET（PHI @ ATL：組合報價 1\.89 倍 &lt;2\.0；SAS @ DAL：組合報價 1\.97 倍 &lt;2\.0）。以下顯示最近有落注日（2026-12-04）紀錄。/);
  assert.match(html1,/WAS @ MIA/);

  const actMixed=[
    {id:'nba:2026-12-04:WAS_MIA:ladbrokes_sgm',day:'2026-12-04',game_tag:'WAS_MIA',event_name:'WAS @ MIA',decision:'BET',no_bet_reason:null,odds:2.5},
    {id:'nba:2026-12-04:SAC_MEM:ladbrokes_sgm',day:'2026-12-04',game_tag:'SAC_MEM',event_name:'SAC @ MEM',decision:'NO_BET',no_bet_reason:'no_c_combo',odds:null},
  ];
  const api2=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],featured_records:[],ladbrokes_records:[won],ladbrokes_activity:actMixed}}}}});
  const html2=api2.renderSportsWorkspace('nba');
  assert.match(html2,/2026-12-04 另有 1 場已分析（0 場取得組合報價）但 NO_BET（SAC @ MEM：未有合資格 C 組合）。/);
});

test('tennis prop labels raw, no-vig and pricing probabilities separately', () => {
  const api=loadTemplateFunctions(EMPTY_DASHBOARD_DATA);
  const html=api.tennisRenderBets([{kind:'prop',state:'pending',event_name:'A vs B',selection:'A',odds:2,model_probability:.6162,no_vig_market_probability:.4634,pricing_probability:.47,legs:[]}]);
  assert.match(html,/原始模型 61/);
  assert.match(html,/去水市場 46/);
  assert.match(html,/定價用機率 47/);
});

test('tennis visible price formats timestamp in Sydney MM-DD HH:mm and mobile CSS rules wrap without clipping', () => {
  const { formatSydneyStamp, tennisRenderBets } = loadTemplateFunctions(EMPTY_DASHBOARD_DATA);
  assert.equal(formatSydneyStamp('2026-12-06T12:36:04Z'), '12-06 23:36');
  assert.equal(formatSydneyStamp('2026-12-06T13:05:00Z'), '12-07 00:05');
  assert.equal(formatSydneyStamp('2026-07-06T12:36:04Z'), '07-06 22:36');
  for (const junk of ['', null, undefined, 'not-a-date']) {
    assert.equal(formatSydneyStamp(junk), '');
  }

  const card = tennisRenderBets([{
    id: 't-1', kind: 'featured', featured: true, state: 'pending',
    event_name: 'Player One vs Player Two', selection: 'Player One',
    market: 'match_winner', odds: 1.85,
    visible_price: { status: 'visible', odds: 1.8, captured_at: '2026-12-06T12:36:04Z' },
  }]);
  assert.match(card, /凍結價 · 最新可見價 1\.80（12-06 23:36）/);
  assert.doesNotMatch(card, /2026-12-06T12:36:04Z/);

  const template = fs.readFileSync(new URL('../static_template.html', import.meta.url), 'utf8');
  assert.match(template, /\.tennis-pick-odds\{min-width:0;flex-shrink:1;/);
  assert.match(template, /\.tennis-pick-odds small\{display:block;overflow-wrap:anywhere;/);
  assert.match(template, /\.tennis-pick-odds small:first-child\{display:inline\}/);
  assert.match(template, /@media \(max-width:480px\)\{[\s\S]*?\.tennis-pick-panel\{flex-direction:column;align-items:flex-start\}[\s\S]*?\.tennis-pick-odds\{text-align:left\}/);
  assert.match(template, /\.tennis-edge-legend\{display:flex;flex-wrap:wrap;/);
  assert.match(template, /\.sports-notice > span \{ min-width: 0; overflow-wrap: anywhere; \}/);
  assert.match(template, /\.history-card__event \{[^}]*overflow-wrap: anywhere;/);
  assert.match(template, /\.bet-record-head>div\{min-width:0;overflow-wrap:anywhere\}/);
  assert.match(template, /\.sports-record > div:first-child \{ min-width: 0; overflow-wrap: anywhere; \}/);
});


test('daily problem board shows missing reviews for all domains', () => {
  const t = loadTemplateFunctions();
  const html = t.renderDailyProblemBoard();
  assert.match(html, /每日問題板/);
  assert.equal((html.match(/未有覆盤/g) || []).length, 4);
});


test('boards show automatic follow-up, escape text and flag stale status', () => {
  const row = {queued: 1, working: 0, fixed: 2, failed: 0, needs_kelvin: 1, errors: 0,
    items: [{title: '<b>x</b>', domain: 'au', status_text: '排緊隊'}]};
  const board = (at) => ({learning_board: {auto_follow: {checked_at: at, boards: {problem_board: row}}}});
  const fresh = loadTemplateFunctions(board(new Date().toISOString()));
  const html = fresh.renderDailyProblemBoard();
  assert.match(html, /自動跟進：排緊隊 1・修好 2・等你決定 1/);
  assert.match(html, /&lt;b&gt;x/);
  assert.equal(fresh.lbFollow('gaps'), '');
  assert.match(loadTemplateFunctions(board('2026-01-01T00:00:00Z')).lbFollow('problem_board'), /自動跟進過期/);
});


test('learning board marks stale data, ledger failures and investigation availability', () => {
  const day = (status) => ({date: '2026-12-07', items: [], investigate_status: status});
  const learning_board = {status: 'valid', generated_at: new Date(Date.now() - 37 * 3600000).toISOString(),
    hypotheses_error: '假設帳讀取失敗', domains: {au: {label: 'AU', days: []}},
    daily_problem_board: {domains: {au: {days: [day('missing'), day('available')]}}}};
  const t = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA, learning_board});
  assert.match(t.renderLearningBoard(), /過期/);
  assert.match(t.renderLearningBoard(), /假設帳讀取失敗/);
  const html = t.renderDailyProblemBoard();
  assert.match(html, /冇調查檔/);
  assert.match(html, /調查已完成/);
  assert.match(html, /抽取錯誤 —/);
  assert.match(html, /抽取錯誤 0/);
  learning_board.generated_at = new Date().toISOString();
  assert.doesNotMatch(loadTemplateFunctions({...EMPTY_DASHBOARD_DATA, learning_board}).renderLearningBoard(), /過期/);
});


test('problem board warns of stale data and unread investigation cases', () => {
  const learning_board = {generated_at: new Date(Date.now() - 37 * 3600000).toISOString(),
    daily_problem_board: {domains: {au: {days: [{date: '2026-12-07', items: [], investigate_status: 'partial', investigate_failed_cases: 2, ai_status: 'error'}]}}}};
  let html = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA, learning_board}).renderDailyProblemBoard();
  assert.match(html, /過期/);
  assert.match(html, /調查未完成（2 個案讀唔到）/);
  assert.match(html, /AI 假設 —/);
  learning_board.generated_at = new Date().toISOString();
  html = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA, learning_board}).renderDailyProblemBoard();
  assert.doesNotMatch(html, /過期/);
});

test('fallback and failed investigations are not reported as empty findings', () => {
  const day = {date: '2026-12-07', items: [], investigate_status: 'partial', investigate_failed_cases: 2,
    investigate_read_cases: 0, ai_status: 'python_fallback', investigate: {summary: {cases: 2}, cases: []}};
  const learning_board = {generated_at: new Date().toISOString(), domains: {au: {label: 'AU', days: [day]}},
    daily_problem_board: {domains: {au: {days: [day]}}}};
  const t = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA, learning_board});
  const problem = t.renderDailyProblemBoard();
  const legacy = t.renderLearningBoard();
  assert.match(problem, /AI 假設 —/);
  assert.match(problem, /AI 未產生假設（寫手：python 後備）/);
  for (const html of [problem, legacy]) assert.match(html, /調查未完成（2 個案讀唔到）/);
  assert.match(legacy, /讀咗 0 個個案/);
  assert.doesNotMatch(legacy, /今日冇搵到有出處嘅線索/);
});


test('Bet Return paper section renders book-specific prices and missing reasons',()=>{
  const pick={platform:'Ladbrokes',leg_count:4,game_tag:'A_B',odds:2.5,p_win:.4,p_one_miss:.3,bet_edge:0,ev_bonus:.21,ev_cash:.3,state:'one_miss',legs:[
    {player:'LB Player',market:'pts',line:20,price_book:'Ladbrokes',leg_price:1.6,leg_edge:.025,sb_price:9.99},
    {player:'Wrong book',market:'reb',line:5,price_book:'Sportsbet',leg_price:9.99,leg_edge:.99}]};
  const tracking={status:'valid',records:[],featured_records:[],bet_return_days:[{target_date:'2026-01-01',picks:[pick],game_reasons:{'3':{'C_D':'quote_below_2'}}}]};
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking}}}});
  const html=api.renderSportsWorkspace('nba');
  assert.match(html,/Bet Return SGM（紙上盤）/);
  assert.match(html,/Ladbrokes 4 腿/); assert.match(html,/腿價 1\.60 · 腿 edge/);
  assert.match(html,/單計全中，模型同賠率持平/);
  assert.match(html,/長遠每 \$10 預期：用退注碼計 \+\$2\.1、當現金計 \+\$3\.0/);
  assert.match(html,/title="[^"]*注單 edge 0%/);
  assert.match(html,/title="[^"]*退注碼只當 7 成現金（c=0\.70）[^"]*EV（c=0\.70）\+21%｜EV（c=1\.0）\+30%/);
  assert.match(html,/失一腳退注碼/);
  assert.match(html,/3 腿 C_D：報價低於 2\.0/);
  assert.doesNotMatch(html,/9\.99|99%/);
});

test('Bet Return cards share the SGM card layout, jerseys, both book links, and sit after Ladbrokes',()=>{
  const pick={target_date:'2026-01-01',platform:'Sportsbet',leg_count:3,game_tag:'SAS_MEM',odds:2.4,p_win:.4,p_one_miss:.3,bet_edge:0,ev_bonus:.2,ev_cash:.3,state:'pending',legs:[
    {player:'Victor Wembanyama',team:'SAS',market:'pts',line:25,price_book:'Sportsbet',leg_price:1.3,leg_edge:.01,state:'won',actual:31},
    {player:'Ja Morant',team:'MEM',market:'ast',line:6,price_book:'Sportsbet',leg_price:1.4,leg_edge:.02,state:'pending',actual:null}]};
  const event={day:'2026-01-01',game_tag:'SAS_MEM',event_name:'SAS @ MEM',start_time_utc:'2099-01-01T13:40:00+11:00'};
  const tracking={status:'valid',records:[{...event,sportsbet_event_id:11256929}],featured_records:[],ladbrokes_records:[],
    ladbrokes_activity:[{...event,ladbrokes_event_id:'d7a3826e-871c-4a11-84fd-9267c4910ba5',ladbrokes_event_name:'Memphis Grizzlies vs San Antonio Spurs'}],
    bet_return_days:[{target_date:'2026-01-01',picks:[pick],game_reasons:{}}]};
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking}}}});
  const html=api.renderSportsWorkspace('nba');
  const br=html.slice(html.indexOf('Bet Return SGM'));
  assert.ok(html.indexOf('Ladbrokes SGM（紙上追蹤）')<html.indexOf('Bet Return SGM'));
  assert.match(br,/class="bet-record bet-record--upcoming"/);
  assert.match(br,/aria-label="SAS 球衣"[\s\S]*aria-label="MEM 球衣"/);
  assert.match(br,/sportsbet\.com\.au\/betting\/basketball-us\/nba\/sas-at-mem-11256929/);
  assert.match(br,/https:\/\/ladbrokes\.com\.au\/sports\/basketball\/usa\/nba\/memphis-grizzlies-vs-san-antonio-spurs\/d7a3826e-871c-4a11-84fd-9267c4910ba5#same-game-multi/);
  assert.match(br,/得分 25\+/); assert.match(br,/<b>31<\/b><small>實際<\/small>/); assert.match(br,/1 \/ 2 腳命中/);
});

test('Bet Return legs open the same 點解揀 panel as SGM, with the Bet Return rule note and no banker ticks',()=>{
  const why={p_s:.9,p_final:.8,l10:[27,22,18],avg:22.3,p_l10_base_rate:.9,hit_l5:1,cov:.2,rule:null};
  const pick={target_date:'2026-01-01',platform:'Ladbrokes',leg_count:4,game_tag:'TOR_OKC',odds:2.52,p_win:.39,p_one_miss:.41,bet_edge:-.01,ev_bonus:.26,ev_cash:.39,state:'pending',legs:[
    {player:'Scottie Barnes',team:'TOR',market:'pts',line:20,price_book:'Ladbrokes',leg_price:1.25,leg_edge:0,p_final:.7961,why,state:'pending',actual:null},
    {player:'Three Shooter',team:'OKC',market:'fg3m',line:2,price_book:'Ladbrokes',leg_price:1.3,leg_edge:0,p_final:.78,why,state:'pending',actual:null},
    {player:'No Why',team:'OKC',market:'reb',line:8,price_book:'Ladbrokes',leg_price:1.2,leg_edge:0,p_final:.79,why:null,state:'pending',actual:null}]};
  const tracking={status:'valid',records:[],featured_records:[],bet_return_days:[{target_date:'2026-01-01',picks:[pick],game_reasons:{}}]};
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking}}}});
  const br=api.renderSportsWorkspace('nba').split('Bet Return SGM')[1];
  assert.match(br,/<button type="button" class="leg-row"[^>]*onclick="nbaToggleLeg\(this\)"/);
  assert.match(br,/點解揀 Scottie Barnes 得分 20\+？/);
  assert.match(br,/三分 2\+/);
  assert.match(br,/點解揀 Three Shooter 三分 2\+？/);
  assert.doesNotMatch(br,/>[^<]*fg3m/i);
  assert.match(br,/模型估全中 39%、失一腳（有退注）41%/);
  assert.match(br,/單計全中，模型比賠率估低 1%/);
  assert.match(br,/長遠每 \$10 預期：用退注碼計 \+\$2\.6、當現金計 \+\$3\.9/);
  assert.match(br,/title="[^"]*注單 edge −1%/);
  assert.match(br,/title="[^"]*退注碼只當 7 成現金（c=0\.70）[^"]*EV（c=0\.70）\+26%｜EV（c=1\.0）\+39%/);
  assert.match(br,/近 3 場實際/); assert.match(br,/79\.6%|79\.61%/);
  assert.match(br,/目標係推高「全中＋只失一腳（有退注）」機率，所以同 Sportsbet 穩膽 SGM 揀出嚟唔同/);
  assert.doesNotMatch(br,/穩膽入選條件/); assert.doesNotMatch(br,/穩膽 SGM 係「命中率」產品/);
  assert.match(br,/呢張單出嗰陣未有記錄分析數據/);
});

test('tennis header date box prevents YYYY-MM-DD wrapping at 375px without affecting other headers', () => {
  const api = loadTemplateFunctions(EMPTY_DASHBOARD_DATA);
  const html = api.renderSportsWorkspace('tennis');
  assert.match(html, /class="sports-shell sports-shell--tennis"[\s\S]*?<div class="page-head">[\s\S]*?<div class="date"><strong>\d{4}-\d{2}-\d{2}<\/strong>/);

  const template = fs.readFileSync(new URL('../static_template.html', import.meta.url), 'utf8');
  assert.match(template, /^\.sports-shell--tennis \.page-head>div:first-child\{min-width:0\}$/m);
  assert.match(template, /^\.sports-shell--tennis \.date\{white-space:nowrap;flex-shrink:0;max-width:none\}$/m);
  assert.match(template, /@media \(max-width:480px\)\{[\s\S]*?\.sports-shell--tennis \.date\{padding:6px 10px;font-size:var\(--text-(?:2xs|3xs)\)\}[\s\S]*?\.sports-shell--tennis \.date strong\{font-size:var\(--text-sm\)\}/);
});

test('learning board renders hypothesis context safely', () => {
  const learning_board = {status: 'valid', generated_at: new Date().toISOString(), domains: {au: {label: 'AU', days: []}}, hypotheses: [{
    title: '測試', domain: 'au', state: 'watching', cohort: [],
    prior_experiments: [{id: 'EXP-20260101-01', verdict: '<REJECT>'}],
    progress: {days: 1, need_days: 30, n: 2, need_n: 200}, next_gate: 'L3 夠數判', blocked_reason: ['等數據']
  }]};
  const html = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA, learning_board}).renderLearningBoard();
  for (const text of ['舊 EXP', '樣本進度', '下一關', '卡住原因', 'EXP-20260101-01', '等數據']) assert.ok(html.includes(text));
  assert.ok(!html.includes('<REJECT>'));
});


test("guest jockey chip is display only and does not duplicate jockey tags", () => {
  const api = loadTemplateFunctions();
  const guest = { low_record: true, class: "strong", rides_365: 29, past_rides: 10, top3_rate: 20 };
  const chip = api.renderGuestJockey(guest);
  assert.match(chip, /客串・港績好/);
  assert.match(chip, /未入分（探索性，EXP 待登記）/);
  assert.equal(api.renderGuestJockey({ ...guest, low_record: false }), "");
  const html = api.renderVerdictChips({ guest_jockey: guest, analysis_summary: { tags: {good: [{label: '騎師擅此程', scored: true}, {label: '好檔', scored: true}]}}});
  assert.doesNotMatch(html, /騎師擅此程/);
  assert.match(html, /好檔/);
});


test('blended HKJC tags state engine points and the smaller final effect', () => {
  const { renderTagChips } = loadTemplateFunctions();
  const html = renderTagChips({ tags: { good: [
    { key: 'draw', label: '好檔', scored: true, impact: 2.8, final_impact: 0.41 },
    { key: 'trial', label: '試閘好', scored: true, impact: 1.5 },
  ] } });
  assert.match(html, /入分（引擎分 \+2\.8；混合新模型後，同場分差約 \+0\.41）/);
  assert.match(html, /入分（對綜合分 \+1\.5）/);
});


test('daily pick evidence uses the effect left after the new model blend', () => {
  const app = loadTemplateFunctions();
  const good = [{ label: '好檔', scored: true, impact: 2.8, final_impact: 0.41 }, { label: '試閘好', scored: true, impact: 1.5 }];
  const text = tags => app.wcEvidence({ analysis_summary: { tags: { good: tags } } }, 'good').replace(/<[^>]+>/g, '');
  assert.equal(text(good), '試閘好 +1.5 分');
  assert.equal(text(good.slice(0, 1)), '好檔 +0.41 分');
});


test('guest jockey combines trial and jockey signals into one tooltip', () => {
  const api = loadTemplateFunctions();
  const guest = { low_record: true, class: 'strong', rides_365: 4, past_rides: 5, top3_rate: 20 };
  const summary = {tags: {good: [
    {key: 'race_jockey_work', label: '甲親自試閘 1 次', why: '近 21 日試閘', scored: false},
    {label: '騎師擅此程', why: '同程表現', scored: true, impact: 1.5},
    {label: '好檔', scored: true}
  ]}};
  const html = api.renderGuestJockey(guest, summary) + api.renderVerdictChips({guest_jockey: guest, analysis_summary: summary});
  assert.equal((html.match(/verdict__chip(?: verdict__chip--info)?"/g) || []).length, 2);
  assert.match(html, /title="[^"<>]*甲親自試閘 1 次[^"<>]*近 21 日試閘/);
  assert.match(html, /title="[^"<>]*騎師擅此程[^"<>]*入分（對綜合分 \+1.5）/);
  assert.match(html, />客串・港績好</);
  assert.match(html, />好檔</);
});


test('guest jockey combines CSV tags including jockey trainer signal', () => {
  const api = loadTemplateFunctions();
  const guest = {low_record: true, class: 'strong', rides_365: 5, past_rides: 5, top3_rate: 20};
  const summary = {tags: {good: [{label: '騎練訊號 +4.5', why: '組合表現', scored: true, impact: 4.5}]}};
  const html = api.renderGuestJockey(guest, summary) + api.renderVerdictChips({guest_jockey: guest, analysis_summary: summary});
  assert.equal((html.match(/verdict__chip(?: verdict__chip--info)?"/g) || []).length, 1);
  assert.match(html, /title="[^"]*騎練訊號 \+4.5/);
});

test('guest jockey combines Logic summary fallback without CSV', () => {
  const api = loadTemplateFunctions();
  const guest = {low_record: true, class: 'strong', rides_365: 5, past_rides: 5, top3_rate: 20};
  const summary = {plus: [{label: '騎練訊號', impact: 4.5, why: '組合表現'}]};
  const html = api.renderVerdictChips({guest_jockey: guest, analysis_summary: summary});
  assert.equal((html.match(/verdict__chip(?: verdict__chip--info)?"/g) || []).length, 1);
  assert.match(html, /title="[^"]*騎練訊號/);
  assert.doesNotMatch(html, />騎練訊號/);
});

test('multiple jockey signals merge when there is no guest label', () => {
  const api = loadTemplateFunctions();
  const summary = {tags: {good: [{label: '騎師擅此程', scored: true}, {label: '騎練訊號', why: '組合表現', scored: true}]}};
  const html = api.renderVerdictChips({analysis_summary: summary});
  assert.equal((html.match(/verdict__chip(?: verdict__chip--info)?"/g) || []).length, 1);
  assert.match(html, /title="[^"]*騎練訊號[^"]*組合表現/);
});


test('purton choice takes priority over first ride, in either order', () => {
  const api = loadTemplateFunctions();
  for (const tags of [[{key: 'first_ride', label: '首次策騎'}, {key: 'purton_chose', label: '潘頓揀咗呢匹'}], [{key: 'purton_chose', label: '潘頓揀咗呢匹'}, {key: 'first_ride', label: '首次策騎'}]]) {
    const html = api.renderVerdictChips({analysis_summary: {tags: {note: tags}}});
    assert.equal((html.match(/verdict__chip(?: verdict__chip--info)?"/g) || []).length, 1);
    assert.match(html, />潘頓揀咗呢匹</);
    assert.match(html, /title="[^"]*首次策騎/);
  }
});

test('ranking preserves report scores and grades with missing or partial CSV', () => {
  const api = loadTemplateFunctions();
  const report = `**📊 全場綜合戰力排名**

| 排名 | 馬號 | 馬名 | 綜合戰力分 | Grade |
|---:|---:|---|---:|---|
| 1 | 2 | 馬乙 | 75.9 | A |
| 2 | 1 | 馬甲 | 71.4 | B |`;
  for (const horses of [
    [{horse_number: 1, ability_score: null}, {horse_number: 2, ability_score: null}],
    [{horse_number: 1, ability_score: null}, {horse_number: 2, ability_score: 75.9, rank: 1, analysis_summary: {}}],
  ]) {
    const html = api.renderBattlefieldOverview(report, horses, null, {race_number: 1});
    assert.match(html, /馬乙[\s\S]*75\.9[\s\S]*>A<[\s\S]*馬甲[\s\S]*71\.4[\s\S]*>B</);
  }
});

test('legacy jockey labels without keys merge with keyed signals', () => {
  const api = loadTemplateFunctions();
  for (const tags of [[{label: '首次策騎'}, {label: '潘頓揀咗呢匹'}], [{key: 'first_ride', label: '首次策騎'}, {label: '潘頓揀咗呢匹'}]]) {
    const html = api.renderVerdictChips({analysis_summary: {tags: {note: tags}}});
    assert.equal((html.match(/verdict__chip(?: verdict__chip--info)?"/g) || []).length, 1);
    assert.match(html, />潘頓揀咗呢匹</);
    assert.match(html, /title="[^"]*首次策騎/);
  }
});

test('legacy downtier-to-jockey and regular-jockey-chose labels merge as jockey chips', () => {
  const api = loadTemplateFunctions();
  for (const label of ['上仗甲贏今仗轉潘頓', '上仗艾兆禮贏、今仗轉潘頓', '上仗甲跑第2、今仗轉潘頓', '上仗甲贏、今仗轉布文']) {
    const html = api.renderVerdictChips({analysis_summary: {tags: {note: [{key: 'first_ride', label: '首次策騎'}, {label}]}}});
    assert.equal((html.match(/verdict__chip(?: verdict__chip--info)?"/g) || []).length, 1, label);
    assert.ok(html.includes(`>${label}<`), label);
    assert.match(html, /title="[^"]*首次策騎/);
  }
  for (const label of ['甲棄 3 號揀呢匹', '布文棄 12 號揀呢匹']) {
    const html = api.renderVerdictChips({analysis_summary: {tags: {good: [{label: '騎師擅此程', scored: true}], note: [{label}]}}});
    assert.equal((html.match(/verdict__chip(?: verdict__chip--info)?"/g) || []).length, 1, label);
    assert.ok(html.includes(`>${label}<`), label);
    assert.match(html, /title="[^"]*騎師擅此程/);
  }
  const separate = api.renderVerdictChips({analysis_summary: {tags: {note: [{label: '上仗甲贏、今仗轉潘頓'}, {label: '上仗未贏、今仗轉泥地'}]}}});
  assert.equal((separate.match(/verdict__chip(?: verdict__chip--info)?"/g) || []).length, 2);
});

test('missing CSV keeps report ranking, score and grade', () => {
  const api = loadTemplateFunctions();
  const source = `**📊 全場綜合戰力排名**

| 排名 | 馬號 | 馬名 | 綜合戰力分 | Grade | 資料完整度 | 風險分 | 情境標記 |
|---:|---:|---|---:|---|---:|---:|---|
| 1 | 2 | 馬乙 | 75.9 | A | 70 | 20 | |
| 2 | 1 | 馬甲 | 71.4 | B | 65 | 25 | |`;
  const horses = [{horse_number: 1, horse_name: '馬甲', ability_score: null, analysis_summary: null, guest_jockey: {low_record: true, class: 'strong'}}, {horse_number: 2, horse_name: '馬乙', ability_score: null, analysis_summary: null}];
  const html = api.renderBattlefieldOverview(source, horses, {race_number: 1});
  assert.ok(html.indexOf('馬乙') < html.indexOf('馬甲'));
  for (const value of ['75.9', '71.4', 'A', 'B']) assert.ok(html.includes(value));
  assert.doesNotMatch(html, />0\.0</);
});


test('guest tooltip retains jockey facts in legacy reports without CSV', () => {
  const api = loadTemplateFunctions();
  const html = api.renderVerdictChips({guest_jockey: {low_record: true, class: 'strong', past_rides: 5, rides_365: 5}, advantage: '騎師擅此程\n好檔'});
  assert.match(html, /title="[^"]*騎師擅此程/);
  assert.doesNotMatch(html, />騎師擅此程</);
  assert.match(html, />客串・港績好</);
});

test('NBA 精選 shows known signed buffer without inventing missing values',()=>{
  const rec=(id,buffer)=>({id,day:'2026-12-15',event_name:'A @ B',game_tag:'A_B',start_time_utc:'2099-01-01T00:00:00Z',odds:1.8,stake:1,edge:0.08,p_model:0.6,p_fair:0.52,state:'pending',legs:[{player:'P',market:'ast',stat:'AST',ou_line:4.5,side:'under',signed_buffer:buffer}]});
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],featured_records:[rec('a',0.5),rec('b',null),rec('c',-0.7)]}}}}});
  api.setSportsTabForTest('featured');const html=api.renderSportsWorkspace('nba');
  assert.match(html,/帶方向緩衝 \+0\.5/);assert.match(html,/帶方向緩衝 -0\.7/);
  assert.equal((html.match(/帶方向緩衝/g)||[]).length,2);
  assert.match(html,/Points ≥1\.5、其他 ≥0\.5/);assert.match(html,/唔改模型機率/);
  assert.doesNotMatch(html,/Points 緩衝 1\.5・試上線/);
});

test('NBA 精選 v3 正選同補位都有得分緩衝標籤，舊注冇',()=>{
  const rec=(id,rule,kind='featured')=>({id,rule,tracking_kind:kind,day:'2026-12-24',event_name:'A @ B',game_tag:'A_B',start_time_utc:'2099-01-01T00:00:00Z',odds:1.8,stake:1,edge:0.08,p_model:0.6,p_fair:0.52,state:'pending',legs:[{player:'P',market:'pts',stat:'PTS',ou_line:14.5,side:'under',signed_buffer:1.6}]});
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],featured_forward_counts:{featured_v3_points:7,featured_v2_rollback:9},featured_records:[rec('a','nba-featured-ou-v3'),rec('b','nba-featured-ou-backfill-v2','featured_backfill'),rec('c','nba-featured-ou-v2')]}}}}});
  api.setSportsTabForTest('featured');const html=api.renderSportsWorkspace('nba');
  assert.equal((html.match(/Points 緩衝 1\.5・試上線・forward 監察中/g)||[]).length,2);
  assert.match(html,/監察進度<\/span><strong>7/);
});


test("foreign tag displays insufficient data and its explanation", () => {
  const { renderTagChips } = loadTemplateFunctions();
  const html = renderTagChips({ tags: { note: [{ label: "外隊馬・資料不足，排名參考性低", why: "冇香港往績嘅維度用中性分。紙上海外往績做法會排第 4 名", scored: false }] } });
  assert.match(html, /外隊馬・資料不足，排名參考性低/);
  assert.match(html, /紙上海外往績做法會排第 4 名/);
});

test('L200C note compares with the same field and hides small gaps', () => {
  const { l200cNotes } = loadTemplateFunctions();
  const [slow] = l200cNotes({l200c_c: -0.31});
  assert.equal(slow.label, '上仗尾段比同場乏力 0.31 秒');
  assert.equal(slow.scored, false);
  assert.match(l200cNotes({l200c_c: 0.25})[0].label, /有力 0\.25 秒/);
  for (const c of [0.19, -0.1, 0, null, undefined, NaN]) assert.equal(l200cNotes({l200c_c: c, l200c_d: -1}).length, 0);
});

test('Benter rates show both lines and handle missing values', () => {
  const html = fs.readFileSync(new URL('../static_template.html', import.meta.url), 'utf8');
  const match = html.match(/function renderBenterRates\(row\) \{[\s\S]*?\n\}/);
  const render = vm.runInNewContext(`(${match[0]})`, {esc: value => value});
  const win = {model: 0.12, market: 0.15, combined: 0.14, calibration: 'warmup'};
  const place = {model: 0.38, market: 0.41, combined: 0.4, k: 3, arm: 'bf_place_t10'};
  const output = render({benter_stage2: win, benter_place_stage2: place});
  assert.match(output, /勝 模型12%｜市場15%｜校準中，市場只供參考/);
  assert.match(output, /位 模型38%｜市場41%｜合併40%/);
  assert.match(output, /派 3 位/);
  assert.match(output, /未驗證，未入分/);
  assert.doesNotMatch(render({hkjc_benter_stage2: win}), /位 模型|合併14%/);
  assert.match(render({hkjc_benter_stage2: win, hkjc_benter_place_stage2: place}), /位 模型38%｜市場41%｜合併40%/);
  assert.match(render({benter_stage2: {...win, market: null}}), /市場—/);
  assert.equal(render({}), '');
  assert.match(render({benter_preview_status: 'calibration_preparing'}), /校準準備中/);
  assert.match(render({benter_preview_status: 'calibration_failed'}), /校準失敗/);
  assert.match(render({benter_preview_status: 'betfair_unavailable'}), /Betfair 資料未到/);
  const preview = render({benter_win_preview: win, benter_place_preview: place});
  assert.match(preview, /勝 模型12%｜市場15%｜校準中，市場只供參考/);
  assert.match(preview, /市場比較 · 賽前預覽/);
});



test('exotic shadow shows missing prices and settlement', () => {
  const html = fs.readFileSync(new URL('../static_template.html', import.meta.url), 'utf8');
  const match = html.match(/function renderExoticShadow\(shadow\) \{[\s\S]*?\n\}/);
  assert.ok(match);
  const render = new Function('esc', `${match[0]}; return renderExoticShadow`)(s => String(s));
  const result = render({Q: [{combination: [1, 2], model_probability: .2, odds: null, hit: true, dividend: 30}]});
  assert.match(result, /組合彩池｜Shadow・紙上・未入分/);
  assert.match(result, /未有賠率/);
  assert.match(result, /中 \$30\.00/);
  assert.equal(render(null), '');
});

test('AU run style displays engine label and confidence only when available', () => {
  const { renderRunStyleOutlook } = loadTemplateFunctions();
  const html = renderRunStyleOutlook({source: 'au', label: '後上', consistency: '信心高'});
  assert.match(html, /預計跑法: <strong>後上<\/strong> · 信心高/);
  assert.match(html, /Sportsbet/);
  assert.match(html, /不入評分/);
  assert.equal(renderRunStyleOutlook({source: 'au', label: ''}), '');
});

test('Benter progress is grouped once and details stay in tooltips', () => {
  const html = fs.readFileSync(new URL('../static_template.html', import.meta.url), 'utf8');
  const fn = html.match(/function renderBenterProgress\(arms\) \{[\s\S]*?\n\}/)[0];
  const render = vm.runInNewContext(`(${fn})`, {esc: v => String(v)});
  const result = render([
    {display_group:'Betfair 賽前10分鐘',display_market:'獨贏',label:'累積緊 3／20 個賽日，夠數先校準',arm:'bf_t10',code_version:'v1',last_skip:'機率計唔到 4 場'},
    {display_group:'Betfair 賽前10分鐘',display_market:'位置',label:'測試中 21／60 個賽日',arm:'bf_place_t10',code_version:'v1'},
  ]);
  assert.equal((result.match(/Betfair 賽前10分鐘/g) || []).length, 1);
  assert.match(result, /獨贏／位置・Betfair 賽前10分鐘/);
  assert.match(result, /title="[^"]*bf_t10 v1；最近跳場：機率計唔到 4 場/);
  assert.match(result, /獨贏：累積緊 3／20 個賽日，夠數先校準；位置：測試中 21／60 個賽日/);
  assert.equal(render([]), '');
  const rates = html.match(/function renderBenterRates\(row\) \{[\s\S]*?\n\}/)[0];
  assert.doesNotMatch(rates, /arm_status|armLine/);
});

test('au exotic shadow ok renders runners table and five archived pool tables without actionable prices', () => {
  const html = fs.readFileSync(new URL('../static_template.html', import.meta.url), 'utf8');
  const match = html.match(/function renderAuExoticShadow\(race\) \{[\s\S]*?\n\}/);
  assert.ok(match);
  assert.match(html, /m\.region === 'au' \? renderAuExoticShadow\(analysis\)/);
  const render = new Function('esc', `${match[0]}; return renderAuExoticShadow`)(s => String(s));
  const out = render({
    au_exotic_shadow: {
      status: 'ok',
      source: 'stage2',
      lambdas: [0.8, 0.7, 0.6],
      runners: [
        { no: 1, name: 'Alpha', p_win: 0.2, p_place: 0.5 },
        { no: 3, name: 'Beta', p_win: 0.35, p_place: 0.65 },
      ],
      Q: [
        { combo: [3, 11], p: 0.237, fair_odds: 4.22, bonus80_price: 4.38, price: null },
        { combo: [1, 3], p: 0.237, fair_odds: 4.22, bonus80_price: 4.38, price: 5.0 },
      ],
      Duet: [{ combo: [1, 3], p: 0.4, fair_odds: 2.5, bonus80_price: 3.0, price: 2.4 }],
      Exacta: [{ combo: [3, 1], p: 0.12, fair_odds: 8.33, bonus80_price: 7.67, price: null }],
      Trifecta: [{ combo: [3, 1, 2], p: 0.04, fair_odds: 25.0, bonus80_price: 21.0, price: null }],
      First4: [{ combo: [3, 1, 2, 4], p: 0.015, fair_odds: 66.67, bonus80_price: 54.33, price: null }],
    },
  });
  assert.match(out, /賽前組合估算（未入分）/);
  assert.match(out, /overflow-x:auto/);
  assert.ok(out.indexOf('Beta') < out.indexOf('Alpha'));
  assert.match(out, /35\.0%/);
  assert.match(out, /65\.0%/);
  assert.match(out, /Q（連贏）/);
  assert.match(out, /Duet（位置Q）/);
  assert.match(out, /Exacta（二重彩）/);
  assert.match(out, /Trifecta（三重彩）/);
  assert.match(out, /First4（四重彩）/);
  assert.match(out, /<td>3－11<\/td><td>23\.7%<\/td><td>4\.22<\/td><\/tr>/);
  assert.match(out, /<td>1－3<\/td><td>23\.7%<\/td><td>4\.22<\/td><\/tr>/);
  assert.match(out, /<td>1－3<\/td><td>40\.0%<\/td><td>2\.50<\/td><\/tr>/);
  assert.doesNotMatch(out, /\+18\.5%|94\.8%|-4\.0%|56\.0%|轉現|現金 EV|>5\.00<|>2\.40</);
  assert.match(out, /只列賽前估算機率同合理賠率.*資料來源 stage2/);
  assert.equal(render({}), '');
  assert.equal(render(null), '');
});

test('au exotic shadow non-ok status renders gray reason only without tables', () => {
  const html = fs.readFileSync(new URL('../static_template.html', import.meta.url), 'utf8');
  const match = html.match(/function renderAuExoticShadow\(race\) \{[\s\S]*?\n\}/);
  assert.ok(match);
  const render = new Function('esc', `${match[0]}; return renderAuExoticShadow`)(s => String(s));
  for (const status of ['not_converged', 'ipf_not_converged', 'no_price', 'error']) {
    const out = render({
      au_exotic_shadow: {
        status,
        source: 'early_market',
        runners: [{ no: 1, name: 'ShouldNotShow', p_win: 0.2, p_place: 0.5 }],
        Q: [{ combo: [1, 2], p: 0.1, fair_odds: 10, bonus80_price: 9, price: 8 }],
      },
    });
    assert.match(out, /賽前組合估算（未入分）/);
    assert.match(out, new RegExp(status));
    assert.match(out, /color:var\(--color-text-soft\)/);
    assert.doesNotMatch(out, /<table/);
    assert.doesNotMatch(out, /ShouldNotShow/);
  }
});


test('AU exotic incomplete prices are explained', () => {
  const html = fs.readFileSync(new URL('../static_template.html', import.meta.url), 'utf8');
  const match = html.match(/function renderAuExoticShadow\(race\) \{[\s\S]*?\n\}/);
  const render = new Function('esc', `${match[0]}; return renderAuExoticShadow`)(s => String(s));
  assert.match(render({au_exotic_shadow: {status: 'incomplete_prices'}}), /部分馬匹未有報價/);
});


test('Benter projection matches venue, race and horse, keeps settled and newer values', () => {
  const now = Date.now(), date = '2026-12-18';
  const horse = {horse_number: 1, horse_name: 'Runner'};
  const settled = {horse_number: 2, horse_name: 'Settled', benter_stage2: {market: .8}};
  const meeting = {date, venue: 'Rosehill', region: 'au'};
  const data = {races: {[`${date}|Rosehill`]: {races_by_analyst: {a: [{race_number: 1, start_time: now/1000 + 3600, horses: [horse, settled]}]}}}};
  const {applyBenterProjection, renderBenterRates} = loadTemplateFunctions();
  const projection = {day: date, version: '123456abcdef', pushed_at: new Date(now - 700000).toISOString(), races: [
    {meeting: date + ' Rosehill Race 1-8', race: 1, arm: 'bf_t10', quote_at: 'time', runners: [
      {no: 1, name: 'Runner', f: .2, pi: .3, p: .4}, {no: 2, name: 'Settled', f: .1, pi: .1, p: .1}]}]};
  assert.equal(applyBenterProjection(data, meeting, projection, now), true);
  assert.equal(horse.benter_win_preview.combined, .4);
  assert.equal(settled.benter_stage2.market, .8);
  assert.match(renderBenterRates(horse), /更新延遲/);
  projection.pushed_at = new Date(now - 800000).toISOString();
  projection.races[0].runners[0].p = .9;
  applyBenterProjection(data, meeting, projection, now);
  assert.equal(horse.benter_win_preview.combined, .4);
  projection.day = '2026-12-17';
  assert.equal(applyBenterProjection(data, meeting, projection, now), false);
});

test('Benter empty quotes preserve old values and identical projections do not change', () => {
  const now = Date.now(), date = '2026-12-18';
  const horse = {horse_number: 1, horse_name: 'Runner'};
  const meeting = {date, venue: 'Rosehill', region: 'au'};
  const data = {races: {[`${date}|Rosehill`]: {races_by_analyst: {a: [{race_number: 1, start_time: now/1000 + 3600, horses: [horse]}]}}}};
  const {applyBenterProjection} = loadTemplateFunctions();
  const runner = {no: 1, name: 'Runner', f: .2, pi: .3, p: .4};
  const projection = {day: date, version: '123456abcdef', pushed_at: new Date(now).toISOString(), races: [{meeting: date + ' Rosehill', race: 1, arm: 'bf_t10', runners: [runner]}]};
  assert.equal(applyBenterProjection(data, meeting, projection, now), true);
  assert.equal(applyBenterProjection(data, meeting, projection, now), false);
  runner.f = runner.pi = runner.p = null;
  assert.equal(applyBenterProjection(data, meeting, projection, now), false);
  assert.equal(horse.benter_win_preview.combined, .4);
});

test('Benter clears unavailable only for arms with valid new quotes', () => {
  const now = Date.now(), date = '2026-12-18';
  const horse = {horse_number: 1, horse_name: 'Runner', benter_unavailable_arms: ['bf_t10', 'bf_place_t10']};
  const meeting = {date, venue: 'Rosehill', region: 'au'};
  const data = {races: {[`${date}|Rosehill`]: {races_by_analyst: {a: [{race_number: 1, start_time: now / 1000 + 3600, horses: [horse]}]}}}};
  const runner = {no: 1, name: 'Runner', f: .2, pi: .3, p: .4};
  const projection = {day: date, version: '123456abcdef', pushed_at: new Date(now).toISOString(), races: [
    {meeting: date + ' Rosehill', race: 1, arm: 'bf_t10', runners: [runner]}]};
  const {applyBenterProjection, renderBenterRates} = loadTemplateFunctions();
  assert.equal(applyBenterProjection(data, meeting, projection, now), true);
  assert.deepEqual(Array.from(horse.benter_unavailable_arms), ['bf_place_t10']);
  assert.match(renderBenterRates(horse), /勝 模型20%｜市場30%｜合併40%/);
  assert.doesNotMatch(renderBenterRates(horse), /bf_t10：Betfair 資料未到/);
  assert.match(renderBenterRates(horse), /bf_place_t10：Betfair 資料未到/);
  projection.races = [];
  assert.equal(applyBenterProjection(data, meeting, projection, now), false);
  assert.deepEqual(Array.from(horse.benter_unavailable_arms), ['bf_place_t10']);
});

test('Benter updates a whole race atomically without retaining partial old quotes', () => {
  const now = Date.now(), date = '2026-12-18';
  const horses = [{horse_number: 1, horse_name: 'A'}, {horse_number: 2, horse_name: 'B'}];
  const meeting = {date, venue: 'Rosehill', region: 'au'};
  const data = {races: {[`${date}|Rosehill`]: {races_by_analyst: {a: [{race_number: 1, start_time: now / 1000 + 3600, horses}]}}}};
  const projection = {day: date, version: '123456abcdef', pushed_at: new Date(now).toISOString(), races: [
    {meeting: date + ' Rosehill', race: 1, arm: 'bf_t10', quote_at: 'old', runners: [
      {no: 1, name: 'A', f: .2, pi: .3, p: .4}, {no: 2, name: 'B', f: .3, pi: .4, p: .5}]}]};
  const {applyBenterProjection} = loadTemplateFunctions();
  assert.equal(applyBenterProjection(data, meeting, projection, now), true);
  const old = JSON.stringify(horses);
  projection.pushed_at = new Date(now + 1000).toISOString();
  projection.races[0].quote_at = 'new';
  projection.races[0].runners[0].p = .7;
  projection.races[0].runners[1].f = projection.races[0].runners[1].pi = projection.races[0].runners[1].p = null;
  assert.equal(applyBenterProjection(data, meeting, projection, now), false);
  assert.equal(JSON.stringify(horses), old);
  projection.races[0].runners[1].p = .6;
  assert.equal(applyBenterProjection(data, meeting, projection, now), true);
  assert.equal(horses[1].benter_win_preview.market, null);
  assert.equal(horses[0].benter_win_preview.quote_ts, 'new');
  assert.equal(horses[1].benter_pushed_at, projection.pushed_at);
});

test('rating notes only name a real rating drop and sit with the other notes', () => {
  const { ratingManageNotes, renderTagChips } = loadTemplateFunctions();
  assert.equal(ratingManageNotes({ rating_manage: { first_drop: null, rest_low_rating: false } }).length, 0);
  // 練馬師數字單獨出現唔關匹馬事
  assert.equal(ratingManageNotes({ rating_manage: { trainer_drop_rate: 0.065, trainer_drop_n: 31 } }).length, 0);
  const notes = ratingManageNotes({ rating_manage: { rest_low_rating: true, two_large_defeats_drop: true, trainer_drop_rate: 0.05, trainer_drop_n: 20 } });
  assert.equal(notes.length, 1);
  assert.equal(notes[0].label, '兩仗大敗後減分、休後低分復出');
  assert.match(notes[0].why, /5\.0%（20 匹次/);
  const html = renderTagChips({ tags: {} }, { extraNotes: notes });
  assert.match(html, /留意/);
  assert.match(html, /verdict__chip--info/);
  assert.match(html, /未入分/);
  assert.doesNotMatch(html, /評分管理/);
});

test('portfolio separates prior-day checks and numeric vs AI reviews', () => {
  const dashboard = { ...EMPTY_DASHBOARD_DATA, learning_board: {
    generated_at: new Date().toISOString(), decision_center: {
      research:{status:'missing_queue'}, health:{system:'unknown',date:'2026-12-20',source_date:'2026-12-19',late_jobs:4,
        domains: {nba:{status:'unknown',checks:[
          {id:'sources',status:'unknown',date:'2026-12-19'},
          {id:'runtime',code:'ai_missing',status:'warning',error:'private text'}
        ]},au:{status:'unknown',checks:[{id:'sources',status:'unknown'}]}}}
    }
  }};
  const html=loadTemplateFunctions(dashboard).renderDecisionCenter();
  assert.match(html,/上次總檢 2026-12-19/);
  assert.match(html,/等候今日總檢/);
  assert.match(html,/上次有 4 個排程有警報/);
  assert.match(html,/未有研究清單/);
  assert.match(html,/有數字覆盤，欠 AI 摘要/);
  assert.doesNotMatch(html,/private text|來源未確認|>未確認<\/small>/);
});

test('AU post-run issues report counts separately without mislabelling entries as losses', () => {
  const dashboard = { ...EMPTY_DASHBOARD_DATA, learning_board: {
    generated_at: new Date().toISOString(), decision_center: {
      health: {system:'ok', domains: {au: {status:'warning', checks: [
        {id:'runtime',code:'au_results',count:8,podiums:7,pending:4,pending_priced:2,irregular:1,status:'warning'},
        {id:'runtime',code:'au_benter',matched:6,count:10,pending:3,void:1,unpaired:2,status:'warning'},
        {id:'runtime',code:'au_review',count:8,status:'failed'}
      ]}}}
    }
  }};
  const {renderDecisionCenter} = loadTemplateFunctions(dashboard);
  const html = renderDecisionCenter();
  assert.match(html, /頭三名齊 7\/8 場，4 組待查，當中 2 組有報價，1 匹未列名次/);
  assert.match(html, /入位已配對 6\/10 筆，3 筆待查，1 筆作廢，基準缺 2 場/);
  assert.match(html, /昨日覆盤待核對，應有 8 場/);
  assert.doesNotMatch(html, /待查.*輸|undefined|NaN/);
});

test('daily issues give actionable timing and no internal text or path', () => {
  const dashboard = { ...EMPTY_DASHBOARD_DATA, learning_board: {
    generated_at: new Date().toISOString(), decision_center: {
      decisions: {count: 0, rows: []},
      health: {system:'ok', domains: {nba: {status:'warning', checks: [
        {id:'runtime',slot:'19:00',code:'locked',count:14,locked:13,status:'warning'},
        {id:'runtime',slot:'21:30',code:'slower',baseline_seconds:957,recent_seconds:4020,status:'warning'},
        {id:'runtime',slot:'/Users/private/123',code:'not-approved',status:'warning',error:'secret'},
        {id:'review',status:'ok',count:500}
      ]}}}
    }
  }};
  const {renderDecisionCenter} = loadTemplateFunctions(dashboard);
  const html = renderDecisionCenter();
  assert.match(html, /19:00 撞鎖跳過，近 14 次有 13 次/);
  assert.match(html, /21:30 由 16 增至 67 分鐘/);
  assert.doesNotMatch(html, /Users|secret|not-approved|undefined|NaN/);
});


function fixedTicketForTest() {
  const at = "2026-12-19T01:00:00Z";
  const row = {numbers:[4, 2], p:.15, fair:1/.15, at, price:7, ev:.05};
  return {ticket_preview:{fixed:true,start_at:"2026-12-19T01:05:00Z",
    pools:{Q:{rows:[row,{...row,numbers:[2,6]}]},Trifecta:{rows:[{...row,numbers:[4,2,6]}]}},
    fixed_q_evidence:{status:"verified",numbers:[2,4],captured_at:at,diagnostic_only:true,price:7},
    bonus:{...row,pool:"Q",compared:1,conversion:.9,
      market:{harville:.1,snr:.6,relative_gap:.3,fair:10,cash:-.3,stress5:-.335,stress8:-.356}}}};
}

test("Fixed Q evidence labels only the exact pair at its original valid time", () => {
  const {renderTicketPreview} = loadTemplateFunctions();
  const race = fixedTicketForTest(), ticket = race.ticket_preview;
  const t = Date.parse(ticket.fixed_q_evidence.captured_at);
  const html = renderTicketPreview(race, t + 60000);
  assert.doesNotMatch(html, /暫用/);
  const borrowed = {...race, ticket_preview:{...race.ticket_preview, borrowed_fit_day:'2026-12-18'}};
  assert.match(renderTicketPreview(borrowed, t + 60000), /今日嘅校準未計好，暫用 12 月 18 日嗰份/);
  assert.equal((html.match(/已對照當時獨贏盤/g) || []).length, 1);
  assert.equal((html.replace(/data-receipt-fallback="[^"]*"/g,'').match(/只供回看/g) || []).length, 1);
  assert.match(html,/試算/);
  assert.match(html,/\$9\.00/);
  assert.match(html,/獨贏盤推算平均轉現.*\$6\.00/);
  assert.match(html,/九五折得 -33\.5%.*九二折得 -35\.6%/);
  assert.doesNotMatch(html,/轉現最高/);
  for (const ms of [t+60001, t-1, Date.parse(ticket.start_at)]) {
    assert.doesNotMatch(renderTicketPreview(race, ms), /已對照當時獨贏盤|平均轉現|\$9\.00/);
  }
  assert.doesNotMatch(renderTicketPreview(race, t-1), /當時固定價 7|估計轉現最高/);
  assert.doesNotMatch(renderTicketPreview(race, Date.parse(ticket.start_at)), /估計轉現最高/);
  ticket.fixed_q_evidence.captured_at = "2026-12-19T01:00:01Z";
  assert.doesNotMatch(renderTicketPreview(race, t+2000), /已對照當時獨贏盤/);
});

test("Fixed Q missing or bad provenance never becomes a live comparison", () => {
  const {renderTicketPreview} = loadTemplateFunctions();
  const race = fixedTicketForTest(), ticket = race.ticket_preview;
  const t = Date.parse(ticket.fixed_q_evidence.captured_at);
  const v = ticket.fixed_q_evidence;
  for (const m of [undefined,{status:"stale"},{status:"unverified"},{...v,diagnostic_only:false},
                     {...v,numbers:[2,2]},{...v,numbers:[2,"<svg>"]},{...v,captured_at:"not a time"}]) {
    ticket.fixed_q_evidence = m;
    const view = renderTicketPreview(race,t);
    assert.doesNotMatch(view, /已對照當時獨贏盤|平均轉現|Invalid Date|<svg>/);
    assert.match(view,/只供回看/);
  }
  ticket.fixed_q_evidence = {status:"invalid"};
  const invalid = renderTicketPreview(race,t);
  assert.match(invalid,/已收起/);
  assert.doesNotMatch(invalid,/估計轉現最高/);
  ticket.fixed = false;
  assert.doesNotMatch(renderTicketPreview(race,t),/當時獨贏盤|已收起|Bonus Bet/);
});

test("Bonus estimates require a valid dated SNR single and a consistent conversion", () => {
  const {renderTicketPreview} = loadTemplateFunctions();
  for (const patch of [{pool:"QP"},{price:1},{price:5,conversion:.6},{conversion:1},{at:"2026-12-19T01:00:00"},
                       {at:"2026-12-19T01:00Z"},{pool:"Trifecta",numbers:[4,2,1]},{compared:2},
                       {numbers:[2,6]},{at:"2026-12-19T01:00:01Z"},{market:{}},{market:undefined},
                       {numbers:[4,4]},{numbers:[2,"</span>"]},{compared:0}]) {
    const race = fixedTicketForTest();
    Object.assign(race.ticket_preview.bonus,patch);
    assert.doesNotMatch(renderTicketPreview(race,Date.parse("2026-12-19T01:00:01Z")),/平均轉現|九二折|估計轉現最高/);
  }
});

test('invalid fixed Q never leaks the mismatched price through the market archive', () => {
  const html = fs.readFileSync(new URL('../static_template.html', import.meta.url), 'utf8');
  const match = html.match(/function renderAuExoticShadow\(race\) \{[\s\S]*?\n\}/);
  const render = new Function('esc', `${match[0]}; return renderAuExoticShadow`)(String);
  const shadow = {status: 'ok', runners: [null], Q: [null, {combo:[1,3], price:8.5, p:0.2}],
    Trifecta:[{combo:[1,3,2], price:18.25, p:0.05}]};
  const invalid = {status: 'invalid'};
  for (const race of [{au_exotic_shadow: {...shadow, fixed_q_status:invalid}},
    {au_exotic_shadow:shadow, ticket_preview:{fixed_q_evidence:invalid}}]) {
    const out = render(race);
    assert.match(out, /連贏報價未能核對/);
    assert.doesNotMatch(out, />8\.50<|70\.0%|150\.0%/);
    assert.doesNotMatch(out, />18\.25</);
    assert.match(out, />5\.0%</);
  }
});

test("Fixed quote text expires in an open detail view without a reload", () => {
  const { refreshFixedReceipts,renderTicketPreview } = loadTemplateFunctions();
  const race = fixedTicketForTest();
  const t = Date.parse(race.ticket_preview.bonus.at);
  const html = renderTicketPreview(race, t);
  const expires = [...html.matchAll(/data-receipt-expires="(\d+)" data-receipt-fallback="([^"]*)"/g)];
  assert.equal(expires.length,2);
  const nodes = expires.map(m=>({dataset:{receiptExpires:m[1],receiptFallback:m[2]},
    textContent:"fixture",removeAttribute(name){assert.equal(name,"data-receipt-expires");delete this.dataset.receiptExpires;}}));
  const root = {querySelectorAll:()=>nodes};
  refreshFixedReceipts(root,t+60000);
  assert.equal(nodes[1].textContent,'fixture');
  refreshFixedReceipts(root,t+60001);
  assert.match(nodes[0].textContent,/只供回看/);
  assert.match(nodes[1].textContent,/已過期/);
  race.ticket_preview.start_at = new Date(t+1000).toISOString();
  assert.ok(renderTicketPreview(race,t).includes('data-receipt-expires="'+(t+1000)+'"'));
});

test('Bonus quote requires a unique agreeing model pair, exact timestamp and calendar day', () => {
  const {renderTicketPreview} = loadTemplateFunctions();
  const t=Date.parse('2026-12-19T01:00:00Z');
  for (const change of [
    ticket=>ticket.pools.Q.rows.push({...ticket.pools.Q.rows[0]}),
    ticket=>ticket.pools.Q.rows.shift(),
    ticket=>ticket.pools.Q.rows[0].p=.17,
    ticket=>ticket.fixed_q_evidence.price=6,
    ticket=>ticket.bonus.market.stress5=.4,
    ticket=>ticket.pools.Q.rows[0].at='2026-12-19T01:00:00.000091Z',
    ticket=>ticket.bonus.at='2026-12-19T01:00:00.000001Z',
  ]) {
    const race=fixedTicketForTest();
    change(race.ticket_preview);
    assert.doesNotMatch(renderTicketPreview(race,t+1000), /平均轉現/);
  }
  const race=fixedTicketForTest(), ticket=race.ticket_preview;
  ticket.fixed_q_evidence.captured_at=ticket.pools.Q.rows[0].at=ticket.bonus.at='2026-12-19T01:00:00.000001Z';
  assert.doesNotMatch(renderTicketPreview(race,t), /平均轉現/);
  assert.match(renderTicketPreview(race,t+1), /平均轉現/);
  ticket.fixed_q_evidence.captured_at=ticket.pools.Q.rows[0].at=ticket.bonus.at='2026-11-31T01:00:00Z';
  assert.doesNotMatch(renderTicketPreview(race, Date.parse('2026-12-01T01:00:00Z')), /平均轉現/);
});

test('Source notes distinguish parser observations from verified coverage or betting opportunities', () => {
  const now = new Date().toISOString();
  const te = {status:'warning',observation:{code:'legacy_unverified',review_day:'2026-12-18',secret:'private'}};
  const au = {status:'ok',observation:{diagnostic_only:true,races_expected:46,before_cutoff:true}};
  const health = {domains:{tennis:te,au:au},system:'ok',source_date:now.slice(0,10),date:now.slice(0,10)};
  const dashboard = {...EMPTY_DASHBOARD_DATA, learning_board:{generated_at:now,decision_center:{health}}};
  const draw = () => loadTemplateFunctions(dashboard).renderDecisionCenter();
  assert.match(draw(),/2026-12-18 賽果 · 舊紀錄未有逐項確認/);
  assert.match(draw(),/未到連贏取價時間/);
  assert.doesNotMatch(draw(),/private|46 場有/);
  te.observation={code:'history_store_completed_nonempty',review_day:'2026-12-18',parsed_rows:500,parse_skipped:5};
  au.observation.before_cutoff=false;
  au.observation.race_states={verified_fresh:2,verified_stale:10,evidence_invalid:1};
  assert.match(draw(),/讀到 500 行，未證實全部入庫，跳過 5 行/);
  te.observation.pricing={match_date:'2026-12-20',market_coverage:{expected_events:9,verified_events:8,unknown_events:1,unbound_attempts:1},
    priced_serve_freshness:{scope:'emitted_priced_wta_match_sides',wta_matches:3,match_sides:6,fresh:2,stale:1,no_history:2,unknown:1,secret:'private'}};
  assert.match(draw(),/報價來源配對 8／9 場.*1 次抓取未能辨認.*WTA 已定價 3 場.*6 個球員人次.*2 個有近 30 日.*1 個只得舊資料.*2 個冇可用往績.*1 個未核實/);
  assert.doesNotMatch(draw(),/private/);
  te.observation.lookup={provider:'composite_results',target_date:'2026-12-18',discarded_rows:7,
    target:{state:'nonempty',rows:7},previous:{state:'failed'},next:{state:'not_attempted'},
    tennisexplorer_results:'failed',tennismylife_results:'private'};
  assert.match(draw(),/前一日賽果擷取失敗，同批 7 行暫不採用 · 未完整讀取 TennisExplorer/);
  assert.doesNotMatch(draw(),/private/);
  te.observation.lookup.result_rows_skipped=12;
  assert.match(draw(), /賽果跳過 12 行/);
  te.observation.code='history_store_failed';
  assert.match(draw(), /寫入紀錄失敗/);
  te.observation.lookup.target_date='2026-12-19';
  assert.doesNotMatch(draw(),/同批|未完整讀取/);
  te.observation.pricing.priced_serve_freshness.fresh=3;
  assert.doesNotMatch(draw(),/WTA 已定價/);
  assert.match(draw(),/46 場有 2 場核實到同期連贏價，10 場過期，1 場報價對唔上/);
  au.observation.sealed_timetable_relation={same:15,changed:1,abandoned:2,unknown:1};
  assert.match(draw(),/19 場已封存紀錄嘅開跑時間，15 場吻合，1 場已改時，2 場已取消，1 場未能核實。開跑時間吻合唔代表報價仍然有效/);
  au.observation.fresh_by_timetable={same:0,changed:1,abandoned:0,unknown:1};
  assert.match(draw(), /當中 0 場報價喺總檢時同時間表吻合，1 場已改時，1 場未能核實時間。只供覆查/);
  au.observation.fresh_by_timetable={same:1,changed:2,abandoned:0,unknown:0};
  assert.doesNotMatch(draw(),/報價喺總檢時同時間表吻合/);
  au.observation.sealed_timetable_relation.same=46;
  assert.doesNotMatch(draw(),/已封存紀錄嘅開跑時間/);
  assert.match(draw(),/46 場有 2 場核實到同期連贏價/);
  health.source_date='2025-01-01';
  assert.doesNotMatch(draw(),/讀到 500 行|同期連贏價/);
});

test("forward cards separate verified personal decisions from collection, retry and monitoring", () => {
  const {fbCardHtml} = loadTemplateFunctions();
  const row = {label:'段速', status:'ready', count:79, minimum:60, unit:'場'};
  assert.match(fbCardHtml(row),/夠數待判/);
  for (const [key, text] of [['awaiting_choice','等你決定'],['retry','等系統重試'],
    ['verification','等核實數據'],['monitoring','持續監察']]) {
    const markup = fbCardHtml({...row, review_stage:key});
    assert.ok(markup.includes(text));
    if (key!=='awaiting_choice') assert.doesNotMatch(markup, /等你決定/);
  }
  const closed = fbCardHtml({...row, status:'decided', review_stage:'awaiting_choice', verdict:'tie'});
  assert.match(closed,/打和，維持現狀/);
  assert.doesNotMatch(closed,/等你決定/);
  assert.match(fbCardHtml({...row, review_stage:'toString'}),/夠數待判/);
});

test('AU settlement audit separates failed versus missing, preserving old totals without inference', () => {
  const run = extra => loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,learning_board:{
    generated_at:new Date().toISOString(),decision_center:{decisions:{count:0,rows:[]},
    health:{system:'ok',domains:{au:{status:'warning',checks:[{
      id:'runtime',code:'au_benter',matched:6,count:10,pending:3,void:1,status:'warning',...extra
    }]}}}}}}).renderDecisionCenter();
  assert.match(run({settle_errors:2,missing_place:1}),/3 筆待查（2 筆核對失敗，1 筆未有紀錄）/);
  assert.match(run({settle_errors:3,missing_place:0}),/3 筆待查（3 筆核對失敗）/);
  for(const extra of [{},{settle_errors:2,missing_place:3}]) assert.doesNotMatch(run(extra), /筆核對失敗/);
});

test('HK jackpot announcement is meeting-bound and distinguishes a bonus from a dividend', () => {
  const {renderMeetingJackpots} = loadTemplateFunctions();
  const first = Date.parse('2026-12-20T12:30:00+08:00');
  const row = (legs, amt, extra={}) => ({ordinal:1,legs,jackpot_hkd:amt,estimated_dividend_hkd:9354207,...extra});
  const pools = {'孖T':[row([2,3],0),row([4,5],100000,{ordinal:2})],
    '三T':[row([3,4,5],3000000)],'六環彩':[row([1,2,3,4,5,6],400000,{dividend_kind:'six_up_all_winners'})]};
  const item = {region:'hkjc',venue:'ShaTin',date:'2026-12-20',first_start:first/1000,
    jackpot_summary:{venue:'沙田',races:6,date:'2026-12-20',first_race_at:'2026-12-20T12:30:00+08:00',
    observed_at:'2026-12-19T18:20:00Z',estimated_not_guaranteed:true,pools}};
  const draw = () => renderMeetingJackpots(item,first-1);
  const text = draw();
  assert.match(text,/今日多寶.*三T.*3–5 場.*HK\$300 萬/);
  assert.match(text,/第一口六寶獎.*六關全勝.*HK\$40 萬/);
  assert.match(text,/第二口孖T.*香港時間 02:20/);
  assert.doesNotMatch(text,/第一口孖T|9354207|9,354,207/);
  assert.ok(text.includes('data-receipt-expires="'+first+'"'));
  assert.equal(renderMeetingJackpots(item,first),'');
  assert.equal(renderMeetingJackpots(item,Date.parse('2026-12-19T18:19:00Z')),'');
  for (const delta of [{date:'2026-12-21'},{region:'au'},{venue:'HappyValley'},{first_start:first/1000+10}])
    assert.equal(renderMeetingJackpots({...item,...delta},first-1),'');
  pools['三T'][0].jackpot_hkd=-1;
  assert.equal(draw(),'');
  pools['三T'][0].jackpot_hkd=1;
  pools['孖T'][1].legs=[4,6];
  assert.equal(draw(),'');
});

test('daily research counts are triage only and hide on bad or stale inputs',()=>{
  const render=(intake,ago=0,status='blocked')=>loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,
    learning_board:{generated_at:new Date(Date.now()-ago).toISOString(),decision_center:{
      research:{intake,status,leads:99,missing_evidence:76,privateTitle:'not-public'}
    }}}).renderDecisionCenter();
  const row={drafts:0,evidence:0,history:0,review:0,duplicate:0,uncomparable:0};
  const sample={drafts:2251,evaluated:0,domains:{
    au:{...row,drafts:175,evidence:175},hkjc:{...row,drafts:153,evidence:153},
    nba:{...row,drafts:841,history:841},tennis:{...row,drafts:1082,history:1082}
  }};
  const html=render(sample);
  assert.match(html,/2,251 個構思 · 已完成歷史驗證 0 個/);
  assert.match(html,/175 個待核對賽前資料/);
  assert.match(html,/1,082 個待接駁歷史資料/);
  assert.doesNotMatch(html,/not-public|99 條線索/);
  for(const bad of [{...sample,drafts:2000},{...sample,evaluated:false},{...sample,domains:{}}]){
    assert.match(render(bad),/進度待核對/);
    assert.doesNotMatch(render(bad),/2,251 個構思|99 條線索/);
  }
  assert.doesNotMatch(render(sample,48*3600000),/2,251 個構思/);
  assert.doesNotMatch(render(sample,0,'error'),/2,251 個構思/);
  assert.match(render(null),/99 條線索/);
});

function leaderMatchForTest() {
  return {race_number:1,start_time:Date.parse('2099-01-01T03:00:00Z')/1000,
    leader_gap:{leader:5,second:2,gap:4.5,category:'clear'},
    featured_pick:{status:'pass',leader:5,leader_name:'大步',gap:4.5,ratio:1.8,win:.31,own:{win:.25,places_paid:2,place:.45},failed:[]},
    horses:[{horse_number:5,horse_name:'大步',rank:1,silk_url:'https://x.test/5.svg',
             model_probability:{win:.25,places_paid:2,place:.45,field_n:6,fit_until:'2026-01-01',n_days:20,n_races:198}},
            {horse_number:2,horse_name:'隨風',rank:'2',
             model_probability:{win:.18,places_paid:2,place:.33,field_n:6,fit_until:'2026-01-01',n_days:20,n_races:198}}]};
}

test("Featured picks trust only the backend verdict and an identified active leader", () => {
  const r = leaderMatchForTest();
  const day = "2099-01-01", m = {date:day,region:"au",venue:"Test"};
  const a = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,meetings:[m],
    races:{[day+'|Test']:{meeting:m,races_by_analyst:{Kelvin:[r]}}},
    leader_paper:{au:{cumulative:{settled:0,hits:0}}}});
  a.setActiveRegionForTest("au");
  assert.equal(a.featuredRows([m],day).length,1);
  const view = a.renderFeatured();
  assert.match(view,/大步/);
  assert.match(view,/0 注已結/);
  assert.doesNotMatch(view,/undefined|NaN|3 顯示分|0 待結/);
  for (const change of [
    x=>x.horses[0].withdrawn=true, x=>x.horses[0].is_scratched=true, x=>x.horses[0].horse_name='',
    x=>x.horses.push({...x.horses[0]}), x=>x.abandoned=true, x=>x.featured_pick.leader=9,
    x=>x.horses[0].horse_name='後補馬', x=>delete x.featured_pick.leader_name,      // 同號換咗馬

    x=>delete x.featured_pick.ratio, x=>x.featured_pick.gap=null,
    x=>x.featured_pick.status='no', x=>x.featured_pick.status='waiting', x=>delete x.featured_pick,
  ]) {
    const copy = leaderMatchForTest();
    change(copy);
    a.getRacesDataForTest(m).races_by_analyst.Kelvin[0]=copy;
    assert.equal(a.featuredRows([m],day).length,0);
  }
  // 顯示嘅分差一定係判斷用嗰個；正式排名分差細過或者冇咗都唔影響。
  for (const change of [x=>x.leader_gap={leader:2,second:5,gap:2}, x=>delete x.leader_gap, x=>x.horses[1].scratched=true]) {
    const copy = leaderMatchForTest();
    change(copy);
    a.getRacesDataForTest(m).races_by_analyst.Kelvin[0]=copy;
    assert.match(a.renderFeatured(),/原有模型分數領先第二名 4\.5 分/);
  }
});

test("HKJC race background needs the same identified and active leader pair", () => {
  // 精選改讀 featured_pick 之後，wcLeaderPair 只剩呢個用途；原有嘅身份檢查照留。
  const { wcLeaderPair } = loadTemplateFunctions();
  assert.equal(wcLeaderPair(leaderMatchForTest()).first.horse_number, 5);
  for (const change of [
    x=>x.horses[0].withdrawn=true, x=>x.horses[1].scratched=true, x=>x.horses[0].is_scratched=true,
    x=>x.horses[1].rank=3, x=>x.horses[0].rank=true, x=>x.horses[0].horse_name='',
    x=>x.horses.push({...x.horses[0]}), x=>x.horses.push({...x.horses[0],horse_number:7}),
    x=>x.leader_gap.gap=-3, x=>x.leader_gap.second=5, x=>x.abandoned=true,
  ]) {
    const copy = leaderMatchForTest();
    change(copy);
    assert.equal(wcLeaderPair(copy), null);
  }
});

test("Featured page shows three biggest cards, links the race and says when the trial model is missing", () => {
  const day = "2099-01-01", m = {date:day,region:"au",venue:"Test"};
  const make = edits => { const races = edits.map((edit,i) => { const r = leaderMatchForTest(); r.race_number = i+1;
      r.watch = {url:`https://www.sportsbet.com.au/r${i+1}`,sky:'1'}; r.featured_pick.win = .2 + i/100; edit(r); return r; });
    const a = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,meetings:[m],races:{[day+'|Test']:{meeting:m,races_by_analyst:{Kelvin:races}}},leader_paper:{au:{status:'not_started'}}});
    a.setActiveRegionForTest("au"); a.setNowForTest(Date.parse('2099-01-01T00:00:00Z')); return a.renderFeatured(); };
  const same = () => {};
  const html = make([same,same,same,same]);
  assert.ok(html.indexOf('Test R4') < html.indexOf('Test R3'));
  assert.ok(html.indexOf('其餘 1 匹') < html.indexOf('Test R1') && html.indexOf('其餘 1 匹') > html.indexOf('Test R2'));
  assert.match(html, /href="https:\/\/www\.sportsbet\.com\.au\/r4"/);
  assert.match(html, /5\.svg/); assert.match(html, /23\.0%/); assert.match(html, /原有入位 · 頭二/); assert.match(html, /入位只有原有模型/); assert.match(html, /未證明有賺/);
  assert.match(html, /<b>23\.0%<\/b><small>合併獨贏[\s\S]*?<b>25\.0%<\/b><small>原有獨贏[\s\S]*?<b>45\.0%<\/b><small>原有入位 · 頭二/);   // 入位率旁邊一定有同一模型嘅獨贏率
  assert.match(make([r=>r.featured_pick={status:'no'}]), /今日冇精選/);
  assert.doesNotMatch(make([r=>r.late_scratched=['5']]), /今日冇精選：冇馬過晒三關/);
  assert.doesNotMatch(make([r=>delete r.featured_pick.ratio]), /今日冇精選：冇馬過晒三關/);
  assert.doesNotMatch(make([r=>r.late_scratched=['5']]), /大步/);   // 判完先退出
  // 原有機率仲包住退出馬：後端唔存 own，頁面寫「—」，唔讀賽卡嗰份舊機率
  assert.match(make([r=>{r.late_scratched=['2']; r.featured_pick.own=null;}]), /大步[\s\S]*<b>20\.0%<\/b><small>合併獨贏[\s\S]*<b>—<\/b><small>原有獨贏[\s\S]*<b>—<\/b><small>原有入位</);
  // 開跑後換咗後補、賽卡機率重新計過：仍然只顯示判嗰陣保存嘅數字，唔會同新版入位率拼埋
  const swapped = make([r=>{r.start_time=Date.parse('2098-12-31T23:00:00Z')/1000; r.featured_pick.judged_at=r.start_time-60;
    r.featured_pick.display_horse=structuredClone(r.horses[0]);
    r.featured_pick.display_race={start_time:r.start_time,watch:structuredClone(r.watch)};
    r.horses[0].model_probability={...r.horses[0].model_probability,win:.6,place:.88};
    r.horses[0].silk_url='after.svg'; r.watch.url='https://www.sportsbet.com.au/after';}]);
  assert.match(swapped, /已開跑 · 1 場[\s\S]*<b>20\.0%<\/b><small>合併獨贏[\s\S]*<b>25\.0%<\/b><small>原有獨贏[\s\S]*<b>45\.0%<\/b><small>原有入位/);
  assert.doesNotMatch(swapped, /88\.0%|60\.0%|after\.svg|sportsbet\.com\.au\/after/);
  assert.match(swapped, /sportsbet\.com\.au\/r1/);
  const wait = make([r=>r.featured_pick={status:'waiting'}, r=>r.featured_pick={status:'changed'}]);
  assert.match(wait, /1 場等緊試驗模型 · 1 場資料未能核對，暫不判斷/); assert.doesNotMatch(wait, /今日冇精選|大步/);
  assert.match(make([r=>r.featured_pick={status:'scratched'}]), /1 場有馬退出，等重評/);
  assert.match(make([r=>r.late_scratched=['2']]), /有馬退出，等重評/); assert.doesNotMatch(html, /等重評/);
  assert.match(html, /領先第二名 3 分或以上/);
  const late = make([r=>{r.start_time=1; r.featured_pick={status:'waiting'};}]);   // 已開跑但從來未判過
  assert.match(late, /1 場已開跑，冇賽前判斷紀錄/); assert.doesNotMatch(late, /今日冇精選/);
  for (const bad of [1e20, -1e20]) assert.match(make([r=>r.start_time=bad]), /1 場未有開跑時間/);
  const untimed = make([r=>delete r.start_time]);
  assert.match(untimed, /1 場未有開跑時間/); assert.doesNotMatch(untimed, /今日冇精選/);
  assert.doesNotMatch(make([r=>r.watch.url='https://evil.test/']), /evil\.test|去 Sportsbet/);
});

test("HK featured page states the gate on the same display scale as the card", () => {
  const day = "2099-01-01", m = {date:day,region:"hkjc",venue:"ShaTin"}, r = leaderMatchForTest();
  r.featured_pick.gap = 6.8;
  const a = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,meetings:[m],races:{[day+'|ShaTin']:{meeting:m,races_by_analyst:{Kelvin:[r]}}}});
  a.setActiveRegionForTest("hkjc"); a.setNowForTest(Date.parse('2099-01-01T00:00:00Z'));
  const html = a.renderFeatured();
  assert.match(html, /領先第二名 6\.8 分/); assert.match(html, /領先第二名 約 6\.8 分或以上/); assert.doesNotMatch(html, /領先第二名 3 分/);
  assert.match(html, /贏 31\.2%/);
});

test("Calibration that failed is not called pending", () => {
  const a = loadTemplateFunctions();
  const show = notice => a.renderTicketPreview({horses:[],ticket_preview:{unavailable:true,notice}});
  assert.match(show('not_converged'), /計唔到穩定結果/); assert.match(show('awaiting_fit'), /仲未校準好/);
});

test("Runner chances distinguish legacy top three from place settlement", () => {
  const {renderRunnerChances} = loadTemplateFunctions();
  const r = leaderMatchForTest();
  const table = renderRunnerChances(r.horses);
  assert.match(table,/入前二/);
  assert.match(table,/45\.0%/);
  r.horses[0].withdrawn=true;
  assert.doesNotMatch(renderRunnerChances(r.horses),/大步/);
  r.horses[1].model_probability = {win:.18,top3:.5};
  const old = renderRunnerChances(r.horses);
  assert.match(old,/頭三/);
  assert.match(old,/50\.0%/);
  assert.doesNotMatch(old,/入位|undefined|NaN/);
});

test("Unverified start is distinct from post time and hides all unverified prices", () => {
  const {renderTicketPreview} = loadTemplateFunctions();
  const r = fixedTicketForTest();
  r.ticket_preview.start_at = '2026-12-19T01:05:00';
  const html = renderTicketPreview(r,Date.parse('2026-12-19T01:00:05Z'));
  assert.match(html,/開跑時間未核實/);
  assert.doesNotMatch(html,/已開跑|已過開跑時間|當時固定價|已對照|平均轉現/);
  r.horses = [{horse_number:2,withdrawn:true}];
  assert.doesNotMatch(renderTicketPreview(r),/打和價|平均轉現/);
});

test("Model ticket probabilities keep the QP overlap and tolerate older boards", () => {
  const {renderTicketPreview} = loadTemplateFunctions();
  const race = fixedTicketForTest();
  const pools = race.ticket_preview.pools;
  const display = () => renderTicketPreview(race, Date.parse('2026-12-19T01:00:05Z'));
  assert.doesNotMatch(display(), /<small>至少中一注</);
  pools.QP = {rows:pools.Q.rows, p_any:.24};
  pools.Q.p_any = .3;
  assert.match(display(), /<b>24\.0%<\/b><small>至少中一注/);
  assert.match(display(), /<b>30\.0%<\/b><small>至少中一注/);
  pools.Q.p_any = .24;
  for (const invalid of [NaN, null, '0.1', .09, .31, 1.01]) {
    pools.QP.p_any = invalid;
    assert.doesNotMatch(display(), /<small>至少中一注</);
  }
});

test("HK roving bankers display 24 orders and hide stale or missing ranks", () => {
  const {renderTicketPreview, wcDevelopmentResults} = loadTemplateFunctions();
  const pool = {method:'roving_two', bankers:[9,3], legs:[2,6,1,8], p_any:.24,
    rows:[2,6,1,8].flatMap(n => [[9,3,n],[3,9,n],[9,n,3],[3,n,9],[n,9,3],[n,3,9]].map(numbers => ({numbers,p:.01})))};
  const race = {horses: [9,3,2,6,1,8].map((n,i) => ({horse_number:n, rank:String(i+1), horse_name:'馬'+n})),
    race_number:3, start_time:Date.parse('2026-12-20T08:00:00Z')/1000,
    ticket_preview:{start_at:'2026-12-20T08:00:00Z',fixed:false,pools:{Trifecta:pool},hk_race:'3',
      hk_field:[9,3,2,6,1,8].map(n=>[n,'馬'+n])}};
  const show = r => renderTicketPreview(r,Date.parse('2026-12-20T07:00:00Z'));
  const html = show(race);
  assert.match(html,/兩膽拖四/);
  assert.match(html,/共 24 注/);
  assert.match(html,/超過 \$100 先抵返成本/);
  assert.match(html,/wc-runner__name">馬9</);
  assert.match(html,/<b>24\.0%<\/b><small>中飛機會/);
  assert.equal((html.match(/<b>6\.0%<\/b><\/li>/g) || []).length,4);
  assert.doesNotMatch(html,/做頭膽|未有可核對報價|undefined|NaN/);
  for (const edit of [p => p.rows.pop(), p => p.rows[1] = p.rows[0], p => p.bankers[0] = 4,
        p => p.p_any=.9, p=>p.rows[0].p='0.01', p=>p.legs[1]=1]) {
    const r = structuredClone(race);
    edit(r.ticket_preview.pools.Trifecta);
    assert.doesNotMatch(show(r),/共 24 注/);
  }
  for (const edit of [h=>h[0].withdrawn=true,h=>h[2].rank=4,h=>h[1].horse_number=6,h=>h[1].horse_name='',h=>h[5].horse_name='後補']) {
    const r = structuredClone(race);
    edit(r.horses);
    assert.doesNotMatch(show(r),/共 24 注/);
  }
  for (const changes of [{start_time:race.start_time-1},{race_number:4}]) {
    assert.doesNotMatch(show({...race,...changes}), /共 24 注/);
  }
  const text = wcDevelopmentResults();
  for (const t of ['雙膽互換','342 個賽日','−32.77%','暫時唔設最低賠率','209 日中有 56 日','全失 1 日','全失 44 日','1,154 匹','直路首選']) assert.ok(text.includes(t));
  const topics = Array.from(text.matchAll(/<summary>[^<]+<span>(\d+) 項<\/span><\/summary><dl>([\s\S]*?)<\/dl>/g));
  assert.equal(topics.length,6);
  for (const m of topics) assert.equal((m[2].match(/<dt>/g)||[]).length, Number(m[1]));
});

test('Legacy HK trifecta is not presented on an unverified clock', () => {
  const {renderTicketPreview} = loadTemplateFunctions();
  const race = fixedTicketForTest();
  race.ticket_preview.fixed = false;
  race.ticket_preview.start_at = '2026-12-19T01:05:00';
  race.ticket_preview.pools = {Trifecta: {banker: 1, rows: [{numbers:[1,2,3], p:.1, price:99, ev:9, at:'2026-12-19T01:00:00Z'}]}};
  const html = renderTicketPreview(race, Date.parse('2026-12-19T01:00:05Z'));
  assert.match(html, /開跑時間未核實/);
  assert.doesNotMatch(html, /<h4>三重彩|做頭膽|99\.0|平均轉現/);
});

test("Featured missing paper ledger differs from zero settlements", () => {
  const m = {date:"2099-01-01",region:"au",venue:"Test"};
  const app = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,meetings:[m],
    races:{[m.date+'|Test']:{meeting:m,races_by_analyst:{Kelvin:[leaderMatchForTest()]}}},
    leader_paper:{au:{status:"not_started",cumulative:{settled:0,hits:0,roi:0,pnl:0}}}});
  app.setActiveRegionForTest("au");
  const view = app.renderFeatured();
  assert.match(view,/唔係投注建議，冇計回報/);
  assert.doesNotMatch(view,/紙上 ROI|未入紙上帳|0 注已結|0\.0%|NaN/);
});

test('Evidence label that already carries its score is not printed twice', () => {
  const app = loadTemplateFunctions(EMPTY_DASHBOARD_DATA);
  const line = (label, impact) => app.wcEvidence({analysis_summary:{tags:{good:[{label, impact, scored:true}]}}}, 'good').replace(/<[^>]+>/g, '');
  assert.equal(line('新模型 +2.6', 2.6), '新模型 +2.6 分');
  assert.equal(line('狀態穩定（近6仗 3-1-2-2-2-4）', 5.5), '狀態穩定（近6仗 3-1-2-2-2-4） +5.5 分');
  assert.equal(line('外檔 -1.25', -1.25), '外檔 -1.25 分');
});

test('HK live coverage counts actual windows and never renders unexpected race text', () => {
  const run = extra => loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,learning_board:{
    generated_at:new Date().toISOString(),decision_center:{decisions:{count:0,rows:[]},
    health:{system:'ok',domains:{hkjc:{status:'warning',checks:[{
      id:'runtime',code:'hk_live',matched:10,count:11,races:[2,'<bad-source>'],status:'warning',...extra
    }]}}}}}}).renderDecisionCenter();
  assert.match(run({}), /四個彩池都收到報價 10\/11 個時段，第 2 場欠價/);
  assert.match(run({date:'2026-12-18'}), /<small>2026-12-18<\/small>/);
  assert.doesNotMatch(run({}), /bad-source/);
  assert.match(run({status:'ok', unverified_reason:'missing_readiness'}), /場數未核實（欠抽取記錄）/);
  assert.match(run({unverified_reason:'invalid_readiness'}), /場數未核實（抽取記錄異常）/);
  assert.match(run({matched:12}), /賽前收價待核對/);
  assert.match(run({code:'hk_live_unreadable'}), /賽前收價紀錄未能核對/);
});

test('AU sectionals separate unused score input from identity or clock uncertainty', () => {
  const run = value => loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,learning_board:{
    generated_at:new Date().toISOString(),decision_center:{decisions:{count:0,rows:[]},
    health:{system:'ok',domains:{au:{status:'warning',checks:[{
      id:'runtime',code:'sectional',count:10,sealed:9,pages:1,status:'warning',unverified_segments:value
    }]}}}}}}).renderDecisionCenter();
  assert.match(run(3), /1 場評分時未用到分段頁，3 場分段來源或時間待核對/);
  assert.doesNotMatch(run(11), /11 場分段來源/);
  assert.doesNotMatch(run('<script>'), /<script>/);
});

test('AU 分段異常只列有證據嘅受影響匹數，分開顯示未能核實同缺頁', () => {
  const run = val => loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,learning_board:{
    generated_at:new Date().toISOString(),decision_center:{decisions:{count:0,rows:[]},
    health:{system:'ok',domains:{au:{status:'failed',checks:[{
      id:'runtime',code:'sectional',count:10,sealed:9,status:'failed',horses:100,
      partial_races:2,partial_missing_horses:3,placeholder_impact:val,invalid_cells:29,placeholder_unverified:1
    }]}}}}}}).renderDecisionCenter();
  const text=run(2);
  assert.match(text,/2 匹末段計算受 999 秒異常值影響/);
  assert.match(text,/1 匹有 999 秒異常值，未能核實有冇影響/);
  assert.match(text,/2 場有部分馬匹欠分段頁，共 3 匹/);
  assert.match(text,/異常分段 29 格，冇計入覆蓋/);
  for (const invalid of [0,101,-1,"2","<script>"]) assert.doesNotMatch(run(invalid),/匹末段計算受|<script>/);
});

test("NBA 無比較數據時隱藏研究比較",()=>{
  const ui=loadTemplateFunctions(EMPTY_DASHBOARD_DATA);
  const text=ui.nbaFeaturedCard('today','day');
  assert.doesNotMatch(text,/NBA 球員大細適合做穩膽嗎|45 場|7\.62%|17\.04%|19\.43%/);
});

test('AU 連贏報價檢查失敗有提示', () => {
  const now=new Date().toISOString();
  const dashboard={...EMPTY_DASHBOARD_DATA,learning_board:{generated_at:now,decision_center:{health:{system:'ok',source_date:now.slice(0,10),domains:{au:{status:'ok',observation:{code:'check_unavailable'}}}}}}};
  assert.match(loadTemplateFunctions(dashboard).renderDecisionCenter(),/連贏報價未能檢查/);
});


test('NBA featured v2 displays engine median and hides missing historical values', () => {
  const api = loadTemplateFunctions();
  const row = {day:'2026-12-22', game_tag:'AAA_BBB', event_name:'AAA @ BBB',
    state:'pending', rule:'nba-featured-ou-v2', odds:1.9, edge:.1, p_model:.6, p_fair:.5,
    legs:[{player:'P',market:'pts',stat:'PTS',side:'over',ou_line:9.5,mu:12,median:11,p_over_model:.6}]};
  const html = api.nbaFeaturedSlips([row]);
  assert.match(html, /v2・試上線・forward 監察中/);
  assert.match(html, /預計 12 · 中位 11 · 過線 60%/);
  const old = {...row,rule:'nba-featured-ou-v1',legs:[{...row.legs[0],mu:null,median:null,p_over_model:null}]};
  assert.doesNotMatch(api.nbaFeaturedSlips([old]), /中位 11|v2・試上線/);
  assert.doesNotMatch(html, /Ladbrokes 同注/);
  const lb=p=>api.nbaFeaturedSlips([{...row,ladbrokes_price:p,ladbrokes_captured_at:'2026-12-21T10:05:00Z'}]);
  assert.match(lb(1.95), /悉尼抓[^<]*>Ladbrokes 同注 <b>1\.95<\/b>（較高）/);
  assert.match(lb(1.8), /1\.80<\/b>（較低）/);
  assert.match(lb(1.9), /1\.90<\/b>（一樣）/);
  assert.match(lb(1.899), /1\.90<\/b>（一樣）/);
  assert.match(api.nbaFeaturedSlips([{...row,odds:2.135,ladbrokes_price:2.14}]), /（一樣）/);
});

test('NBA 高緩衝 SGM shows recorded paper tickets and hides missing history', () => {
  const ticket = {day:'2026-12-22',game_tag:'AAA_BBB',snapshot_id:'s',state:'won',profit:1,
    price:2,p_joint:.7,p_joint_adj:.68,ev_raw:.4,ev_adj:.36,
    legs:[{player:'A',market:'pts',line:5,signed_buffer:3,nb_median:8}]};
  const show=sgm_buffer_records=>nbaBeforeThreeLines({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],featured_records:[],featured_forward_counts:{sgm_buffer:1},sgm_buffer_records}}}}}).renderSportsWorkspace('nba');
  assert.match(show([]),/未有紙上單：2026-12-21 起每晚 21:00/);
  const html=show([ticket]);
  assert.match(html,/高緩衝 SGM（紙上追蹤）/);
  assert.match(html,/class="bet-record bet-record--won"/);
  assert.match(html,/緩衝 \+3\.0 · 中位 8/);
  assert.match(html,/校準 EV 36%/);
  assert.match(html,/forward 1 \/ 100 張/);
});


test('NBA 高緩衝 SGM respects selected history month', () => {
  const ticket = day => ({day, game_tag:day, state:'won', profit:1, price:2, p_joint:.7, p_joint_adj:.7, ev_raw:.4, ev_adj:.4,
    legs:[{player:'A',market:'pts',line:5,signed_buffer:3,nb_median:8}]});
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],sgm_buffer_records:[ticket('2026-11-15'),ticket('2026-12-15')]}}}}});
  api.setNbaPeriod('history','m:2026-11');
  const html=api.nbaSgmBufferSection(true);
  assert.match(html,/2026-11-15/);
  assert.doesNotMatch(html,/2026-12-15/);
});

test('NBA 高緩衝 SGM baseline follows selected period', () => {
  const ticket = day => ({day, state:'won', profit:1, price:2, p_joint:.7, p_joint_adj:.7, ev_raw:.4, ev_adj:.4,
    legs:[{player:'A',market:'pts',line:5,signed_buffer:3,nb_median:8}]});
  const baseline={days:[{day:'2026-11-15',bets:2,wins:1,profit:1},{day:'2026-12-15',bets:1,wins:0,profit:-1}],incomplete_days:['2026-12-15']};
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],sgm_buffer_records:[ticket('2026-11-15'),ticket('2026-12-15')],sgm_buffer_baseline:baseline}}}}});
  api.setNbaPeriod('history','m:2026-11');
  const html=api.nbaSgmBufferSection(true);
  assert.match(html,/現行 SGM 同期：2 注 · 中 1 · ROI \+50%/);
  assert.doesNotMatch(html,/同期現行 SGM 資料未齊/);
});

test('NBA 大細 SGM renders both arms before 今日 SGM 明細 and never shows yesterday as today', () => {
  const makeTicket = (day, state, extra = {}) => ({
    day, game_tag: 'BOS_LAL', sportsbet_event_id: '555666', state, profit: state === 'one_miss' ? -0.3 : null,
    price: 6.5, p_win: 0.22, p_one_miss: 0.44, ev: 0.43, ev_return: 0.738,
    legs: [
      {player: 'Jayson Tatum', team: 'BOS', market: 'pts', ou_line: 25.5, side: 'over', price: 1.9, p_model: 0.62, p_fair: 0.52, edge: 0.10, signed_buffer: 1.8},
      {player: 'LeBron James', team: 'LAL', market: 'reb', ou_line: 7.5, side: 'under', price: 1.85, p_model: 0.60, p_fair: 0.53, edge: 0.07, signed_buffer: 0.9},
      {player: 'Jaylen Brown', team: 'BOS', market: 'ast', ou_line: 4.5, side: 'over', price: 2.1, p_model: 0.58, p_fair: 0.48, edge: 0.10, signed_buffer: null},
    ],
    ...extra,
  });
  const api = loadTemplateFunctions({
    ...EMPTY_DASHBOARD_DATA,
    sports_feed: {sports: {nba: {tracking: {
      status: 'valid', records: [], featured_records: [],
      featured_forward_counts: {ou_sgm_buffer: 3, ou_sgm_value: 2, sgm_buffer: 1},
      ou_sgm_buffer_records: [makeTicket('2026-12-22', 'pending')],
      ou_sgm_value_records: [makeTicket('2026-12-20', 'one_miss')],
      sgm_buffer_records: [],
    }}}},
  });
  api.setNowForTest(Date.parse('2026-12-21T11:30:00Z'));
  const html = api.renderSportsWorkspace('nba');
  assert.ok(html.indexOf('大細 SGM（紙上）') < html.indexOf('今日 SGM 明細'));
  assert.match(html, /大細高緩衝 SGM/);
  assert.match(html, /高價值大細 SGM/);
  assert.match(html, /舊版對照：高緩衝 SGM（milestone 2–3 腳，EXP-20261221-01，照記照判）/);
  assert.match(html, /得分 大 25\.5/);
  assert.match(html, /籃板 細 7\.5/);
  assert.match(html, /預計命中 62%/);
  assert.match(html, /edge \+10pp/);
  assert.match(html, /緩衝 \+1\.8/);
  assert.match(html, /預計全中 22%/);
  assert.match(html, /啱啱錯一腳 44%/);
  assert.match(html, /EV \+43%/);
  assert.doesNotMatch(html, /含退款 EV \+73\.8%/);
  assert.match(html, /bos-at-lal-555666/);
  assert.match(html, /forward 3 \/ 100 張/);
  assert.match(html, /forward 2 \/ 100 張/);
  // Yesterday's settled value ticket must NOT appear as tonight's card
  assert.match(html, /今晚未有紙上單/);
  assert.doesNotMatch(html, /2026-12-20 · 21:00 真報價/);
});

test('NBA 大細 SGM follows SGM latest target day and lists older pending separately under 之前未結算', () => {
  const makeTicket = (day, state) => ({
    day, game_tag: 'BOS_LAL', sportsbet_event_id: '555666', state, profit: null,
    price: 6.5, p_win: 0.22, p_one_miss: 0.44, ev: 0.43, ev_return: 0.738,
    legs: [
      {player: 'Jayson Tatum', team: 'BOS', market: 'pts', ou_line: 25.5, side: 'over', price: 1.9, p_model: 0.62, p_fair: 0.52, edge: 0.10, signed_buffer: 1.8},
      {player: 'LeBron James', team: 'LAL', market: 'reb', ou_line: 7.5, side: 'under', price: 1.85, p_model: 0.60, p_fair: 0.53, edge: 0.07, signed_buffer: 0.9},
      {player: 'Jaylen Brown', team: 'BOS', market: 'ast', ou_line: 4.5, side: 'over', price: 2.1, p_model: 0.58, p_fair: 0.48, edge: 0.10, signed_buffer: null},
    ],
  });
  const makeSgm = day => ({
    day, game_tag: 'BOS_LAL', event_name: 'BOS @ LAL', stake: 1, odds: 2.2, state: 'pending', legs: [],
  });
  // SGM records has 2026-12-22 -> targetDay is 2026-12-22; 2026-12-21 pending must appear under 之前未結算
  const api = loadTemplateFunctions({
    ...EMPTY_DASHBOARD_DATA,
    sports_feed: {sports: {nba: {tracking: {
      status: 'valid', records: [makeSgm('2026-12-22')], featured_records: [],
      featured_forward_counts: {ou_sgm_buffer: 1, ou_sgm_value: 0, sgm_buffer: 0},
      ou_sgm_buffer_records: [makeTicket('2026-12-21', 'pending')],
      ou_sgm_value_records: [],
      sgm_buffer_records: [],
    }}}},
  });
  api.setNowForTest(Date.parse('2026-12-21T11:30:00Z'));
  const html = api.nbaOuSgmSection(false);
  assert.match(html, /今晚未有紙上單/);
  assert.match(html, /之前未結算/);
  assert.ok(html.indexOf('今晚未有紙上單') < html.indexOf('之前未結算'));
  assert.ok(html.indexOf('之前未結算') < html.indexOf('2026-12-21 · 21:00 真報價'));

  // When SGM records latest day is still 2026-12-21, it is the target day (not duplicated in 之前未結算)
  const api2 = loadTemplateFunctions({
    ...EMPTY_DASHBOARD_DATA,
    sports_feed: {sports: {nba: {tracking: {
      status: 'valid', records: [makeSgm('2026-12-21')], featured_records: [],
      featured_forward_counts: {ou_sgm_buffer: 1, ou_sgm_value: 0, sgm_buffer: 0},
      ou_sgm_buffer_records: [makeTicket('2026-12-21', 'pending')],
      ou_sgm_value_records: [],
      sgm_buffer_records: [],
    }}}},
  });
  api2.setNowForTest(Date.parse('2026-12-21T11:30:00Z'));
  const html2 = api2.nbaOuSgmSection(false);
  assert.match(html2, /2026-12-21 · 21:00 真報價/);
  assert.doesNotMatch(html2, /之前未結算/);

  // Regression: when SGM is still on 2026-12-21, buffer has 2026-12-21 pending, and value already has 2026-12-22 pending,
  // targetDay must be 2026-12-22 so value 22nd shows in main area and buffer 21st pending moves under 之前未結算.
  const api3 = loadTemplateFunctions({
    ...EMPTY_DASHBOARD_DATA,
    sports_feed: {sports: {nba: {tracking: {
      status: 'valid', records: [makeSgm('2026-12-21')], featured_records: [],
      featured_forward_counts: {ou_sgm_buffer: 1, ou_sgm_value: 1, sgm_buffer: 0},
      ou_sgm_buffer_records: [makeTicket('2026-12-21', 'pending')],
      ou_sgm_value_records: [makeTicket('2026-12-22', 'pending')],
      sgm_buffer_records: [],
    }}}},
  });
  api3.setNowForTest(Date.parse('2026-12-21T11:30:00Z'));
  const html3 = api3.nbaOuSgmSection(false);
  const valStart = html3.indexOf('高價值大細 SGM');
  const bufPart = html3.slice(0, valStart);
  const valPart = html3.slice(valStart);
  assert.match(valPart, /2026-12-22 · 21:00 真報價/);
  assert.doesNotMatch(valPart, /今晚未有紙上單/);
  assert.doesNotMatch(valPart, /之前未結算/);
  assert.match(bufPart, /今晚未有紙上單/);
  assert.match(bufPart, /之前未結算/);
  assert.ok(bufPart.indexOf('今晚未有紙上單') < bufPart.indexOf('之前未結算'));
  assert.ok(bufPart.indexOf('之前未結算') < bufPart.indexOf('2026-12-21 · 21:00 真報價'));
});


test("HKJC 速報分開列示，正式賽果先計入進度同場地統計",()=>{
  const t={starts:1,w:[1,0,0,0],top3:1,top4:1};
  const bias={draw:{inner:t,middle:t,outer:t},style:{front:t,middle:t,back:t}};
  const m={day:'2026-12-20',venue:'ST',scheduled:11,jockeys:[],trainers:[],combos:[],bias,
    races:[{race:1,provisional:false,placed:[]},{race:2,provisional:true,placed:[{pos:1,horse:'快馬',jockey:'甲',trainer:'乙'}]}]};
  const data={status:'valid',latest_is_today:true,meetings:[m]};
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,hkjc_insights:data});
  const html=api.renderHkjcInsights();
  assert.match(html,/正式賽果<\/span><b>1<\/b><small>\/ 11 場/);
  assert.match(html,/第 2 場係速報/);
  assert.match(html,/1 場冠亞季（共 3 個位）/);
  assert.equal((html.match(/ins-chip--done/g)||[]).length,1);
  assert.equal((html.match(/ins-chip--pending/g)||[]).length,1);
  api.setInsights('tab','results');
  const results=api.renderHkjcInsights();
  assert.match(results,/第 1 場 · 正式/);
  assert.match(results,/第 2 場 · 速報/);
  assert.match(results,/快馬/);
  api.showInsights();
  api.saveRacingView("v-next");
  api.setInsights("tab","overview");
  api.restoreRacingView();
  assert.match(api.renderHkjcInsights(),/第 2 場 · 速報/);
  const stale=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,hkjc_insights:{...data,stale:true}});
  assert.match(stale.renderHkjcInsights(),/上次嘅紀錄/);
  assert.doesNotMatch(stale.renderHkjcInsights(),/即場更新/);
  assert.deepEqual(Object.keys(stale.hkjcInraceBias({date:m.day,scenario:{}},'draw')),[]);
  const partial=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,hkjc_insights:{...data,incomplete:true,
    meetings:[{...m,scheduled:1,races:[{...m.races[0],race:7,rail:'<script>'}]}]}});
  const gap=partial.renderHkjcInsights();
  assert.match(gap,/部分場次資料暫缺/);
  assert.match(gap,/第 7 場/);
  assert.doesNotMatch(gap,/即場更新|<script>/);
  assert.deepEqual(Object.keys(partial.hkjcInraceBias({date:m.day,scenario:{}},'draw')),[]);
  partial.setInsights('tab','results');
  assert.doesNotMatch(partial.renderHkjcInsights(),/<script>/);
});


test("HKJC 過關研究按逐日核實總回款重算，分注同三關不可撈亂",()=>{
  const template=fs.readFileSync(new URL("../static_template.html",import.meta.url),"utf8");
  const text=template.split("每日三匹，分開買定過三關？</dt><dd>")[1].split("</dd>")[0];
  // Aggregate returns on the same jointly verified dates from EXP-192, cross-checked by EXP-195.
  const days=342;
  const pct=gross=>((gross/days-1)*100).toFixed(2).replace("-","−")+"%";
  assert.ok(text.includes(days+" 個賽日"));
  for (const [market,single,treble] of [["獨贏",890.75/3,198.983],["位置",910.35/3,229.91949]]) {
    assert.ok(text.includes(market+"分注 "+pct(single)+"，三關 "+pct(treble)+"。"),market);
  }
});

test("每日分差最大一場嘅命中、位置回報同兩關比較用返同一批賽日",()=>{
  const template=fs.readFileSync(new URL("../static_template.html",import.meta.url),"utf8");
  const text=template.split("淨揀每日分差最大嗰場，會唔會有賺？</dt><dd>")[1].split("</dd>")[0];
  const pct=gross=>((gross/342-1)*100).toFixed(2).replace("-","−")+"%";
  assert.ok(text.includes("342 日，首選贏 130 次，獨贏回報 "+pct(318.1)));
  assert.ok(text.includes("入位 242 次（"+(24200/342).toFixed(2)+"%），位置回報 "+pct(318.57)));
  assert.ok(text.includes("位置平分兩注 "+pct((318.57+299.33)/2)+"，過兩關 "+pct(274.336)));
});

function reviewPick(day, side, state, model, fair, tag='BOS_NYK'){
 const begin=day+'T01:10:00Z', end=day+'T05:10:00Z';
 return {day,id:'nba:'+day+':'+tag+':featured',game_tag:tag,tracking_kind:'featured',state,
    stake:1,odds:1.9,p_model:model,p_fair:fair,edge:.1,profit:state==='won'?.9:-1,event_name:'BOS @ NYK',
    published_at:day+'T00:00:00Z',start_time_utc:begin,settled_at:end,
    legs:[{player:'Test',team:'BOS',market:'ast',ou_line:5.5,stat:'AST',state,side,price:1.9,actual:state==='won'?3:7}]};
}
function reviewPanel(rows){
 const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{
   status:'valid',records:[],featured_inception_date:'2026-11-11',featured_records:rows}}}}});
 api.setSportsTabForTest('featured');
 return api;
}
test('NBA 細分按揀選方向計預期，兩邊用相同分母，按所選日期更新',()=>{
 const rows=[
   reviewPick('2026-11-12','under','won',.7,.54),
   reviewPick('2026-11-13','under','lost',.6,.5),
   reviewPick('2026-11-14','over','lost',.55,.47),
   reviewPick('2026-11-14','under','void',.82,.73,'DEN_LAL'),
   reviewPick('2026-11-15','under','pending',.79,.63)
 ];
 const api=reviewPanel(rows);
 const html=api.renderSportsWorkspace('nba');
 assert.match(html,/命中率同預計差幾遠？<span>細 2 注、大 1 注/);
 assert.ok(html.includes('細</th><td>1/2</td><td>50%</td><td>65%</td><td>52%'));
 assert.ok(html.includes('大</th><td>0/1</td><td>0%</td><td>55%</td><td>47%'));
 assert.match(html,/呢段時間有 3 個賽日/);
 api.setNbaPeriod('featured','day');
 assert.doesNotMatch(api.renderSportsWorkspace('nba'),/命中率同預計差幾遠/);
});
test('NBA 無可信時間、重覆場次、欠機率或未結算不進命中比較',()=>{
 const one=reviewPick('2026-11-12','under','won',.6,.55);
 const rows=[one,{...one,id:'dupe'},
    {...reviewPick('2026-11-13','over','won',.9,.5),published_at:'2026-11-13T01:11:00Z'},
    {...reviewPick('2026-11-14','over','lost',.8,.4),settled_at:'2026-11-14T04:00:00'},
    reviewPick('2026-11-15','under','won',null,.6),
    reviewPick('2026-11-16','under','won',.9,1.2),
    {...reviewPick('2026-11-17','over','lost',.9,.3),settled_at:'2099-11-17T04:00:00Z'},
    reviewPick('2026-11-18','over','lost',.7,.52)];
 const html=reviewPanel(rows).renderSportsWorkspace('nba');
 assert.match(html,/命中率同預計差幾遠？<span>大 1 注/);
 assert.match(html,/另有 7 注時間、機率或場次未核實/);
 const none=reviewPanel(rows.slice(0,-1)).renderSportsWorkspace('nba');
 assert.match(none,/暫時比較唔到/);
 assert.doesNotMatch(none,/命中率同預計差幾遠/);
});

test('NBA 高緩衝 SGM：排喺今日 SGM 明細前，每腿有隊徽、中文項目、預計命中、近 10 場分析，卡有 edge 同 Sportsbet 連結',()=>{
  const day=new Intl.DateTimeFormat('en-CA',{timeZone:'Australia/Sydney'}).format(new Date(NBA_OLD_LAYOUT_NOW));
  const r={...{"row_type": "decision", "legs": [{"explain": {"avg": 8.3, "expect": {"games": 28, "minutes": 23.3, "mu": 7.48, "opponent_factor": 0.977, "per_minute": 0.3286}, "l10": [6.0, 12.0, 7.0, 10.0, 5.0, 9.0, 7.0, 11.0, 9.0, 7.0], "median": 8.0, "minutes_l10": 23.0, "opponent": "MIN"}, "line": 4.0, "market": "reb", "p_final": 0.9252, "player": "Khaman Maluach", "price": 1.06, "side": "over", "team": "PHX", "signed_buffer": 4.0881240000000005, "nb_median": 8}, {"explain": {"avg": 4.0, "expect": {"games": 28, "minutes": 24.0, "mu": 3.61, "opponent_factor": 1.006, "per_minute": 0.1496}, "l10": [1.0, 4.0, 7.0, 6.0, 3.0, 8.0, 3.0, 3.0, 4.0, 1.0], "median": 3.5, "minutes_l10": 24.7, "opponent": "PHX"}, "line": 2.0, "market": "fg3m", "p_final": 0.707, "player": "Bones Hyland", "price": 1.49, "side": "over", "team": "MIN", "signed_buffer": 1.438164, "nb_median": 3}], "status": "selected", "price": 1.6666666666666665, "day": "2026-12-22", "game_tag": "PHX_MIN", "snapshot_id": "20261221-210052-282704", "ticket_id": "c85ecfab49cd5585845e8ce61817fb550ea4c30a852668e749b0ea6bc7adaa94", "p_joint": 0.6541163999999999, "p_joint_adj": 0.6383942659573514, "ev_raw": 0.09019399999999989, "ev_adj": 0.06399044326225223, "state": "pending", "profit": null},day};
  const api=nbaBeforeThreeLines({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[{id:'x',day,game_tag:'PHX_MIN',sportsbet_event_id:'123456',stake:1,odds:2.1,state:'pending',legs:[]}],featured_records:[],sgm_buffer_records:[r]}}}}});
  api.showSport('nba');const html=api.renderSportsWorkspace('nba');
  assert.ok(html.indexOf('高緩衝 SGM')<html.indexOf('今日 SGM 明細'),'buffer section before 今日 SGM 明細');
  assert.match(html,/籃板 4\+/);assert.doesNotMatch(html,/>reb 4/);
  assert.match(html,/預計命中 <b>92\.5%/);assert.match(html,/預計全中/);assert.match(html,/edge <b/);
  assert.match(html,/近 10 場 10\/10 過線/);
  assert.match(html,/sportsbet\.com\.au\/betting\/basketball-us\/nba\/phx-at-min-123456/);
  assert.ok((html.match(/nba-jersey|jersey/g)||[]).length>=4);
});

test('NBA 12-23 次序：精選、Bet Return、舊版 SGM、大細 SGM；逐腳有分析', () => {
  const leg = {player:'Tester',team:'BOS',market:'pts',ou_line:25.5,side:'over',price:2,p_model:.6,p_fair:.5,edge:.1};
  const ticket = (day,state,profit) => ({day,game_tag:'BOS_LAL',state,profit,price:5,p_win:.2,p_one_miss:.4,ev:0,ev_return:.2,legs:[leg,leg,leg]});
  const data = {...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],featured_records:[],sgm_buffer_records:[],ou_sgm_over_records:[{...ticket('2026-12-22','one_miss',-1),bet_return_pick:true},{...ticket('2026-12-23','pending',null),game_tag:'PHX_MIN',bet_return_pick:false},{...ticket('2026-12-23','pending',null),bet_return_pick:true}],bet_return_picks:[{...ticket('2026-12-23','pending',null),source:'ou',bet_return_pick:true}],ou_sgm_value_records:[]}}}}};
  const api=loadTemplateFunctions(data);
  api.setNowForTest(Date.parse('2026-12-22T13:00:00Z'));
  const html=api.renderSportsWorkspace('nba');
  const f=html.indexOf('大細盤精選（紙上）'),b=html.indexOf('大細高緩衝 SGM · 只揀大（紙上）'),v=html.indexOf('🎁 Bet Return 精選（紙上）'),old=html.indexOf('舊版 SGM（里程碑）');
  const end=html.indexOf('賽前分析 ·')>0?html.indexOf('賽前分析 ·'):html.indexOf('舊版 SGM 成績');
  assert.ok(f>=0&&f<old&&old<b);
  assert.doesNotMatch(html,/高價值大細 SGM/);
  assert.equal((html.match(/bet-return-tab/g)||[]).length,1);
  const g=html.indexOf('🎁 Bet Return 精選（紙上）');
  assert.ok(f<g&&g<old&&b<end);
  assert.match(html.slice(g,old),/BOS @ LAL/);
  assert.doesNotMatch(html.slice(b,end),/BOS @ LAL/);
  assert.match(html.slice(b,end),/PHX @ MIN/);assert.match(html.slice(b,end),/喺上面綠框/);
  assert.match(html.slice(g,old),/aria-expanded="false"/);assert.match(html.slice(g,old),/對唔返當晚嘅分析紀錄/);
  const mile={...ticket('2026-12-23','pending',null),source:'milestone',provisional:true,quoted_at:'2026-12-22T10:07:00+00:00',legs:[{player:'Mila',team:'BOS',market:'pts',milestone:15,side:'over',price:1.25,p_model:.78,edge:-.02}]};
  const mApi=loadTemplateFunctions({...data,sports_feed:{sports:{nba:{tracking:{...data.sports_feed.sports.nba.tracking,ou_sgm_over_records:[],bet_return_picks:[mile]}}}}});
  mApi.setNowForTest(Date.parse('2026-12-22T13:00:00Z'));
  const mHtml=mApi.renderSportsWorkspace('nba'),mg=mHtml.indexOf('🎁 Bet Return 精選（紙上）'),mb=mHtml.indexOf('舊版 SGM（里程碑）'),mo=mHtml.indexOf('大細高緩衝 SGM · 只揀大（紙上）');
  assert.match(mHtml.slice(mg,mb),/15\+ · 單腿 1\.25/);assert.match(mHtml.slice(mg,mb),/里程碑 1 腿 SGM/);assert.match(mHtml.slice(mg,mb),/暫定/);assert.match(mHtml.slice(mg,mb),/21:07 真報價/);assert.match(mHtml.slice(mg,mb),/連退款預計回報 <b>\+20%/);
  assert.match(mHtml.slice(mo),/今日冇合資格注單/);
  const oApi=loadTemplateFunctions({...data,sports_feed:{sports:{nba:{tracking:{...data.sports_feed.sports.nba.tracking,bet_return_picks:undefined}}}}});
  oApi.setNowForTest(Date.parse('2026-12-22T13:00:00Z'));
  const oHtml=oApi.renderSportsWorkspace('nba');assert.match(oHtml.slice(oHtml.indexOf('大細高緩衝 SGM · 只揀大（紙上）')),/BOS @ LAL/);
  const uApi=loadTemplateFunctions({...data,sports_feed:{sports:{nba:{tracking:{...data.sports_feed.sports.nba.tracking,status:'unavailable'}}}}});
  uApi.setNowForTest(Date.parse('2026-12-22T13:00:00Z'));
  const uHtml=uApi.renderSportsWorkspace('nba');assert.match(uHtml.slice(uHtml.indexOf('大細高緩衝 SGM · 只揀大（紙上）')),/BOS @ LAL/);
  const pApi=loadTemplateFunctions({...data,sports_feed:{sports:{nba:{tracking:{...data.sports_feed.sports.nba.tracking,status:'partial',bet_return_picks:[{...mile,provisional:false}]}}}}});
  pApi.setNowForTest(Date.parse('2026-12-22T13:00:00Z'));
  const pHtml=pApi.renderSportsWorkspace('nba');assert.match(pHtml,/當晚最高/);assert.doesNotMatch(pHtml,/顯示上次已保存紀錄/);assert.match(pHtml,/部分資料來源未能讀取/);
  const sApi=loadTemplateFunctions({...data,sports_feed:{sports:{nba:{tracking:{...data.sports_feed.sports.nba.tracking,bet_return_picks:[{...mile,provisional:false,quoted_at:null,compared:['milestone']}]}}}}});
  sApi.setNowForTest(Date.parse('2026-12-22T13:00:00Z'));
  const sHtml=sApi.renderSportsWorkspace('nba');assert.match(sHtml,/報價時間待核實/);assert.match(sHtml,/只得一邊有合資格單/);
  assert.match(html.slice(f,v),/今日冇合資格注單/);
  assert.doesNotMatch(html.slice(0,end),/2026-12-22 · 21:00 真報價/);
  assert.match(html.slice(b,end),/ROI -100%/);
  assert.doesNotMatch(html.slice(0,end),/計退款/);
  assert.match(html,/<details class="panel"><summary>舊版 SGM 成績/);
  assert.doesNotMatch(html,/· Ladbrokes（紙上）/);
  const lbTracking={...data.sports_feed.sports.nba.tracking,ou_sgm_over_records:[{...ticket('2026-12-24','pending',null),ladbrokes_price:6.1}],ou_sgm_ladbrokes_records:[{...ticket('2026-12-24','pending',null),book:'ladbrokes'}]};
  const lbApi=loadTemplateFunctions({...data,sports_feed:{sports:{nba:{tracking:lbTracking}}}});
  lbApi.setNowForTest(Date.parse('2026-12-23T13:00:00Z'));
  const lbHtml=lbApi.renderSportsWorkspace('nba'),lbAt=lbHtml.indexOf('大細高緩衝 SGM · Ladbrokes（紙上）');
  assert.ok(lbAt>lbHtml.indexOf('大細高緩衝 SGM · 只揀大（紙上）'));
  const onlyLb=loadTemplateFunctions({...data,sports_feed:{sports:{nba:{tracking:{...lbTracking,ou_sgm_over_records:[]}}}}});
  onlyLb.setNowForTest(Date.parse('2026-12-23T10:30:00Z'));
  assert.match(onlyLb.renderSportsWorkspace('nba'),/今日投注 · 2026-12-24/);
  assert.match(lbHtml.slice(0,lbAt),/Ladbrokes 同單 <b>6\.10 倍<\/b>（較高）/);
  assert.match(lbHtml.slice(lbAt,lbHtml.indexOf('舊 SGM（只追蹤）')),/喺 Ladbrokes 開呢場/);
  assert.doesNotMatch(html,/顯示上次已保存紀錄/);
  const staleApi=loadTemplateFunctions({...data,sports_feed:{sports:{nba:{tracking:{...data.sports_feed.sports.nba.tracking,status:'stale'}}}}});
  staleApi.setNowForTest(Date.parse('2026-12-22T13:00:00Z'));
  assert.match(staleApi.renderSportsWorkspace('nba'),/顯示上次已保存紀錄/);
  const mixApi=loadTemplateFunctions({...data,sports_feed:{sports:{nba:{tracking:{...data.sports_feed.sports.nba.tracking,ou_sgm_buffer_records:[{...ticket('2026-12-23','pending',null),game_tag:'MIA_CHI'}]}}}}});
  mixApi.setNowForTest(Date.parse('2026-12-22T13:00:00Z'));
  const mix=mixApi.renderSportsWorkspace('nba'),watch=mix.indexOf('<summary>觀望：大細高緩衝 SGM 混合版');
  assert.ok(watch>mix.indexOf('大細高緩衝 SGM · 只揀大（紙上）'));
  assert.doesNotMatch(mix.slice(0,watch),/MIA @ CHI/);assert.match(mix.slice(watch,mix.indexOf('舊 SGM（只追蹤）')),/MIA @ CHI/);
  api.setSportsTab('archive');
  const history=api.renderSportsWorkspace('nba');
  assert.match(history,/2026-12-22 · 21:00 真報價/);
});

test('NBA 12-22 賽日仍保留舊版面', () => {
 const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],featured_records:[]}}}}});
 api.setNowForTest(Date.parse('2026-12-22T01:00:00Z'));
 const html=api.renderSportsWorkspace('nba');
 assert.match(html,/今日 SGM 明細/);
 assert.doesNotMatch(html,/舊 SGM（只追蹤）/);
});

test('Kelvin decisions render escaped text, actions, and navigation badge', () => {
  const row = {n:12,digest12:'abcdef123456',title:'<img src=x>',what:'<script>x</script>',gain:'未知',risk:'風險',recommend:'yes',if_yes:'可撤回'};
  const data = {...EMPTY_DASHBOARD_DATA, learning_board:{generated_at:new Date().toISOString(), decision_center:{kelvin_decisions:{pending:[row],later:[],approved:[],resolved:[],errors:0}}}};
  const html = loadTemplateFunctions(data).renderDecisionCenter('kelvin');
  assert.doesNotMatch(loadTemplateFunctions(data).renderDecisionCenter(),/D12/);
  data.learning_board.decision_center.kelvin_decisions.pending = [];
  assert.match(loadTemplateFunctions(data).renderDecisionCenter('kelvin'),/id="kelvin-decisions"[\s\S]*暫時冇嘢要你決定/);
  assert.doesNotMatch(loadTemplateFunctions(data).renderDecisionCenter(),/id="kelvin-decisions"/);
  assert.match(html,/D12/); assert.match(html,/&lt;img/); assert.doesNotMatch(html,/<script>x/);
  assert.match(html,/>批准<\/button>/); assert.match(html,/>唔要<\/button>/); assert.match(html,/>遲啲先<\/button>/); assert.match(html,/我建議批准/);
  assert.match(html,/onclick="wcDecide\(this,'yes'\)"/);
  const template = fs.readFileSync(new URL('../static_template.html',import.meta.url),'utf8');
  assert.match(template,/等你決定 /); assert.match(template,/6 位確認 PIN/); assert.match(template,/type="password" inputmode="numeric"/); assert.doesNotMatch(template,/localStorage\.setItem\([^)]*pin/i);
});

test('Refund picks sit above the featured picks, AU only, metro first', () => {
  const day = '2099-01-03', start = Date.parse('2099-01-03T01:00:00Z')/1000;   // 星期六
  const m = {date:day,region:'au',venue:'Test'};
  const race = extra => ({race:1,start_time:start,final:false,number:'4',name:'<b>x',price:2.5,price_at:'2099-01-02T23:00:00Z',runners:8,third_refund:true,third_refund_edge:true,result:'pending',...extra});
  const feed = {status:'ok',board:null,meetings:[
    {date:day,venue:'Bush',tier:'country',races:[race({start_time:start-600,runners:6,third_refund:false,third_refund_edge:false})]},
    {date:day,venue:'Test',tier:'metro',races:[race(),race({race:7,final:true}),{race:2,start_time:start,reason:'joint_favourite'}]}]};
  const load = (refund, region='au') => { const a = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,meetings:[{...m,region}],au_refund:refund,
    leader_paper:{[region]:{status:'not_started'}}}); a.setActiveRegionForTest(region); a.setNowForTest((start-7200)*1000); return a.renderFeatured(); };
  const html = load(feed);
  assert.ok(html.indexOf('退款優惠精選') < html.indexOf('澳馬精選'));
  assert.ok(html.indexOf('大馬場') < html.indexOf('Bush'));
  assert.match(html, /暫定，10:30 定/); assert.match(html, />已定</);
  assert.match(html, /再有一匹退出就只退第 2/); assert.match(html, /只跑第 2 退 · 舊數據未證實/);
  assert.equal(html.match(/頭六場 · 可能有優惠/g).length, 2);
  assert.equal(html.match(/· Test R1</g).length, 1);   // 首選唔喺「其餘」再出一次
  assert.match(html, /全日得一張就揀呢匹/);
  assert.ok(html.indexOf('Test R1') < html.indexOf('各馬場其餘選擇 · 2 場可以落'));   // 最好一張唔使撳開
  assert.match(html, /\+11\.5%/); assert.match(html, /唔係呢匹馬嘅預計/);
  const invalid = structuredClone(feed); invalid.meetings[1].races[0].result = 'void'; invalid.meetings[1].races[1].price = null;
  invalid.meetings[0].races[0].third_refund = null;
  const invalidHtml = load(invalid);
  assert.doesNotMatch(invalidHtml, /獨贏 0\.00/);
  assert.doesNotMatch(invalidHtml, /<b>\+11\.5%<\/b>/);
  assert.doesNotMatch(invalidHtml, /各馬場其餘選擇 · [1-9] 場可以落/);
  const gone = structuredClone(feed); Object.assign(gone.meetings[1].races[1], {scratched:true,number:'14',name:''});
  assert.match(load(gone), /14 號（已退出）/); assert.equal(load(gone).match(/嗰場有優惠先落/g).length, html.match(/嗰場有優惠先落/g).length - 1); assert.match(load(gone), /各馬場其餘選擇 · 1 場可以落/);
  const noTime = structuredClone(feed); noTime.meetings[1].races.forEach(r => delete r.start_time); noTime.meetings.push({date:day,venue:'Empty',races:[]});
  assert.match(load(noTime), /時間待定/); assert.doesNotMatch(load(noTime), /全日得一張[\s\S]*· Test R1<[\s\S]*各馬場其餘選擇|Invalid|NaN/);
  const badStamp = structuredClone(feed); badStamp.meetings[1].races[0].price_at = 'broken';
  assert.match(load(badStamp), /獨贏 2\.50<\/b> · 8 匹/);   // 取價時間壞咗：唔寫時間，成頁照出
  assert.match(html, /1 場可以落、1 場跳過/); assert.match(html, /嗰場有優惠先落/);
  assert.match(html, /R2 兩匹同價熱門/); assert.match(html, /未有結算/);
  assert.doesNotMatch(html, /<b>x|undefined|NaN/);
  assert.match(load({...feed,board:{bets:12,metrics:{actual_refund:{roi:.1},ordinary:{roi:-.05}}}}), /12 注已結 · 連退款 \+10\.0% · 普通 -5\.0%/);
  assert.match(load({status:'unavailable'}), /暫時讀唔到退款優惠精選/);
  assert.doesNotMatch(load(undefined), /退款優惠精選/);
  assert.doesNotMatch(load(feed,'hkjc'), /退款優惠精選/);
});


test('trial model renders results, empty states, escapes names and switches tabs', () => {
  const horse = {no:'1',name:'<img src=x>',result_pos:'2',p:.42,rank_new:1,rank_current:2,rank_blend:2};
  const totals = {races:1,new:{champion:1,top2_any_hit:1,good_positional:0,gold:0},current:{},blend:{}};
  const api = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,hkjc_trial_model:{totals,meetings:[{date:'2026-12-23',races:[{race:'1',horses:[horse],metrics:{blend:{champion:true,top2_any_hit:true}}}]}]}});
  const html = api.renderTrialModel();
  assert.match(html,/賽果第 2 名/); assert.match(html,/42\.0%/); assert.doesNotMatch(html,/首選唔同/); assert.match(html,/首選贏/);
  assert.match(html,/&lt;img src=x&gt;/); assert.doesNotMatch(html,/<img src=x>/);
  api.showSport('au'); api.showTrial(); assert.deepEqual(Array.from(api.getTrialStateForTest()), ['horses','trial']);
  api.showSport('hkjc'); assert.deepEqual(Array.from(api.getTrialStateForTest()), ['horses','dashboard']);
  assert.match(loadTemplateFunctions().renderTrialModel(),/等第一個賽日賽果/);
  assert.match(loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,hkjc_trial_model:{status:'unavailable'}}).renderTrialModel(),/暫時讀唔到資料/);
});

test('HK trial row shows the engine trial delta only when non-zero', () => {
  const h = (no, rank, extra) => ({no:String(no),name:`馬${no}`,p:.3,rank_blend:rank,rank_new:rank,rank_current:rank,...extra});
  const html = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA, hkjc_trial_model:{meetings:[{date:'2026-12-23',races:[{race:'1',
    horses:[h(1,1,{trial_score_delta:6.7}),h(2,2,{trial_score_delta:-1.24}),h(3,3,{trial_score_delta:0}),h(4,4,{trial_score_delta:0.04}),h(5,5,{trial_score_delta:'6.7'}),h(6,6,{})]}]}]}}).renderTrialModel();
  assert.match(html, /1 馬1<\/strong><small>原有第 1・試驗第 1・試閘 \+6\.7<\/small>/);
  assert.match(html, /2 馬2<\/strong><small>原有第 2・試驗第 2・試閘 -1\.2<\/small>/);
  for (const n of [3,4,5]) assert.match(html, new RegExp(`${n} 馬${n}<\\/strong><small>原有第 ${n}・試驗第 ${n}<\\/small>`));   // 0、四捨五入係 0、唔係數字都唔出
  assert.match(html, /6 馬6<\/strong><small>原有第 6・試驗第 6<\/small>/);   // 舊資料冇呢欄照常顯示
  assert.match(html, /先足額加返試閘分/);
});

test('NBA history tab shows pre-game projection vs actual from the tracking feed, missing as 未有', () => {
  const empty = {n:0,missing:0,pred:null,actual:null,abs_error:null};
  const block = (pts, dnp) => ({dnp, stats:{pts, reb:{n:0,missing:2,pred:null,actual:null,abs_error:null}, ast:empty, fg3m:empty, min:{n:3,missing:0,pred:31.25,actual:29.5,abs_error:2.75}}});
  const review = {status:'valid', window:{from:'2026-12-16',to:'2026-12-29'},
    trailing:block({n:12,missing:1,pred:18.4,actual:20.06,abs_error:4.5},2),
    days:[{day:'2026-12-29',...block({n:5,missing:0,pred:0,actual:21,abs_error:21},1)},{day:'<bad>',...block(empty,0)}]};
  const render = projection => { const api = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA, sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],...(projection ? {projection_review:projection} : {})}}}}});
    api.setSportsTab('archive'); return api.renderSportsWorkspace('nba'); };
  const html = render(review);
  assert.match(html, /<h2>賽前預計對實際<\/h2>/);
  assert.match(html, /出單嗰刻封存嘅估計/); assert.match(html, /上場時間按球季數據估/);
  assert.match(html, /近 14 日：2026-12-16 至 2026-12-29 · 冇上陣 2 人（唔入平均）/);
  assert.match(html, /<th scope="row">得分<\/th><td>18\.4<\/td><td>20\.1<\/td><td>4\.5<\/td><td>12 · 未有 1<\/td>/);
  assert.match(html, /<th scope="row">籃板<\/th><td>未有<\/td><td>未有<\/td><td>未有<\/td><td>0 · 未有 2<\/td>/);   // 缺值唔當 0
  assert.match(html, /<th scope="row">上場時間<\/th><td>31\.3<\/td><td>29\.5<\/td><td>2\.8<\/td><td>3<\/td>/);
  assert.match(html, /2026-12-29 · 冇上陣 1 人[\s\S]*<th scope="row">得分<\/th><td>0<\/td><td>21<\/td>/);   // 真係 0 就寫 0
  assert.doesNotMatch(html, /&lt;bad&gt;|<bad>/);
  assert.match(render({status:'empty',days:[],trailing:null}), /未有已結算嘅封存預計/);
  assert.doesNotMatch(render(null), /賽前預計對實際/);   // 舊 feed 冇呢欄：唔出
});

test('HK trial results describe the displayed blend ranking', () => {
  const data = {...EMPTY_DASHBOARD_DATA, hkjc_trial_model:{meetings:[{date:'2026-12-23',races:[{race:'9',
    horses:[{no:'12',name:'A',rank_blend:1,rank_new:2,rank_current:1,p:.3},{no:'5',name:'B',rank_blend:2,rank_new:1,rank_current:2,p:.4}],
    metrics:{new:{champion:true},blend:{champion:false}}}]}]}};
  const html = loadTemplateFunctions(data).renderTrialModel();
  assert.match(html, /合併模型賽果：首選未贏/);
  assert.doesNotMatch(html, /賽果：首選贏/);
});

test('Trial page ranks the merged order, drops withdrawn runners and shows silks', () => {
  const day = '2099-01-01', m = {date:day,region:'au',venue:'MooneeValley'};
  const h = (no,mix,eng,tab,mix_p) => ({no:String(no),name:`馬${no}`,p_win:.2,p_top3:.5,mix_p,engine_p:.2,rank_mix:mix,rank_engine:eng,rank_tabicl:tab});
  let lost = .3, noRank = false;
  const race = {race_number:1,horses:[2,3].map(n => ({horse_number:n,horse_name:`馬${n}`,silk_url:`https://x.test/${n}.svg`}))};
  const load = () => { const app = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,meetings:[m],races:{[day+'|MooneeValley']:{meeting:m,races_by_analyst:{Kelvin:[race]}}},
    au_trial_model:{progress:{},meetings:[{date:day,meeting:day+' Moonee Valley Race 1-8',races:[{race:'1',horses:[h(3,noRank ? null : 3,2,3,.2),h(1,1,1,1,.5),h(2,2,3,2,lost)]}]}]}});
    app.showTrial('au'); return app.renderTrialModel(); };
  const html = load();
  assert.match(html, /trial-rank">1<\/span><span class="trial-silk"><span[^>]*><img src="https:\/\/x\.test\/2\.svg"/);
  assert.match(html, /2 馬2<\/strong><small>原有第 2・試驗第 1</);
  assert.doesNotMatch(html, /合併獨贏<\/small>/); assert.match(html, /今場未有合併數字/);
  assert.match(html, /已退出：1 馬1/); assert.match(html, /首選唔同/);
  assert.doesNotMatch(html, /冇呢場賽卡/);
  race.horses.push({horse_number:1,horse_name:'改咗名'});
  const renamed = load();
  assert.doesNotMatch(renamed, /已退出/); assert.match(renamed, /1 馬1<[\s\S]*馬名同最新賽卡唔同，待核對/);
  race.horses = [{horse_name:'馬1'},{horse_number:2,horse_name:'馬2'},{horse_number:3,horse_name:'馬3'}];
  assert.doesNotMatch(load(), /已退出/);        // 缺馬號唔等於退出
  race.horses[0].horse_number = 1; race.late_scratched = ['1'];
  assert.match(load(), /已退出：1 馬1/); delete race.late_scratched;
  race.horses = [1,2,3].map(n => ({horse_number:n,horse_name:''})); race.late_scratched = ['1'];
  assert.match(load(), /已退出：1 馬1/); delete race.late_scratched;   // 馬名全部對唔上，明確退出都要認
  race.horses = [2,3].map(n => ({horse_number:n,horse_name:`馬${n}`})); noRank = true;
  assert.match(load(), /trial-rank">1<[\s\S]*2 馬2<[\s\S]*trial-rank">—<[\s\S]*3 馬3</); noRank = false;   // 冇名次排最尾
  race.horses = [];
  assert.match(load(), /冇呢場賽卡可以核對，名單可能包括退出馬/);
  race.horses = [1,2,3].map(n => ({horse_number:n,horse_name:`馬${n}`})); lost = null;
  const partial = load();   // 有一匹冇勝率：成場留空，唔寫 0%
  assert.doesNotMatch(partial, /合併獨贏<\/small>/);
  // 正面：同一份評分檔（trial_same_version，race_snapshot.py 計）先顯示，退出馬剔走再夾返 100%
  lost = .3; race.horses = [1,2,3].map(n => ({horse_number:n,horse_name:`馬${n}`})); race.late_scratched = ['1']; race.trial_same_version = true;
  const shown = load();
  assert.match(shown, /2 馬2<[\s\S]*<strong>60\.0%<\/strong><small>合併獨贏[\s\S]*3 馬3<[\s\S]*<strong>40\.0%<\/strong><small>合併獨贏/);
  assert.doesNotMatch(shown, /今場未有合併數字/);
  // 重評過：用 race_snapshot.py 重新合併嘅勝率同名次；有後備補上就講明
  delete race.trial_same_version; delete race.late_scratched;
  race.trial_mix = {1:{win:.2,rank:3,old:2},2:{win:.3,rank:2,old:3},3:{win:.5,rank:1,old:1}};
  const remixed = load();
  assert.match(remixed, /trial-rank">1<[\s\S]*3 馬3<\/strong><small>原有第 1・[\s\S]*<strong>50\.0%<\/strong>/);
  delete race.trial_mix; race.trial_mix_note = 'added';
  assert.match(load(), /封存後有新馬補上，今場未有合併數字/);
  race.trial_mix_note = 'abandoned'; race.trial_same_version = true;      // 同版但已取消：唔可以退返去封存數
  const off = load();
  assert.match(off, /賽事已取消/); assert.doesNotMatch(off, /合併獨贏<\/small>/);
});

test('HK trial page hides win chances that no longer cover the whole field', () => {
  const day = '2099-01-01', m = {date:day,region:'hkjc',venue:'ShaTin'};
  const race = {race_number:1,win_covers_field:true,trial_same_version:true,horses:[[1,.75],[2,.25]].map(([n,win]) => ({horse_number:n,horse_name:`馬${n}`,model_probability:{win,field_n:2}}))};
  const load = () => { const app = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,meetings:[m],races:{[day+'|ShaTin']:{meeting:m,races_by_analyst:{Kelvin:[race]}}},
    hkjc_trial_model:{meetings:[{date:day,meeting:day+'_ShaTin',races:[{race:'1',horses:[1,2].map(n => ({no:String(n),name:`馬${n}`,p:.5,rank_blend:n,rank_current:n,rank_new:n}))}]}]}});
    app.showTrial('hkjc'); return app.renderTrialModel(); };
  assert.match(load(), /75\.0%<\/strong><small>合併獨贏/);
  delete race.trial_same_version;                  // 賽卡同試驗資料唔係同一份評分檔：唔並排
  assert.doesNotMatch(load(), /75\.0%/);
  race.horses[0].scratched = true;
  assert.match(load(), /資料未能核對，今場暫不判斷/);
  delete race.horses[0].scratched; race.trial_same_version = true;
  race.horses[0].scratched = true; delete race.win_covers_field;   // Python 計（test_featured_picks.py），頁面唔自己再判
  const html = load();
  assert.match(html, /已退出：1 馬1。有馬退出，等重評/); assert.match(html, /今場未有合併數字/); assert.doesNotMatch(html, /25\.0%/);
  // 賽卡已經重評（機率只計現役馬），但退出名單核對唔到：唔好叫人等重評（12-27 Newcastle）
  race.horses.forEach(h => { h.model_probability.field_n = 1; }); delete race.trial_same_version;
  assert.match(load(), /資料未能核對，今場暫不判斷/); assert.doesNotMatch(load(), /等重評/);
  race.horses.forEach(h => { h.model_probability.field_n = 2; }); race.trial_same_version = true;
  race.horses[0].model_probability.win = .01; race.horses[1].model_probability.win = .99;   // 退出嗰匹機率好細，總和睇唔出
  assert.doesNotMatch(load(), /99\.0%/);
  // 試驗資料冇馬名：唔可以得個馬號，賽卡有就用賽卡嗰個
  const app = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,meetings:[m],races:{[day+'|ShaTin']:{meeting:m,races_by_analyst:{Kelvin:[{race_number:1,horses:[{horse_number:1,horse_name:'好馬'}]}]}}},
    hkjc_trial_model:{meetings:[{date:day,meeting:day+'_ShaTin',races:[{race:'1',horses:[1,2].map(n => ({no:String(n),name:'',p:.5,rank_blend:n,rank_current:n,rank_new:n}))}]}]}});
  app.showTrial('hkjc');
  const blank = app.renderTrialModel();
  assert.match(blank, /<strong>1 好馬<\/strong>/); assert.match(blank, /<strong>2 （馬名待核對）<\/strong>/);
});

test('AU trial model renders sealed rankings, probabilities, progress, empty states and stays on AU tab', () => {
  const horse = {no:'1',name:'<script>bad</script>',p_win:.25,p_top3:.61,mix_p:.28,engine_p:.20,rank_mix:1,rank_engine:2,rank_tabicl:1};
  const progress = {races_sealed:12,days_sealed:1,races_collected:0,days_collected:0,target_races:2000,target_days:40,missed_races:2,ready:false,done:false};
  const api = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,au_trial_model:{progress,verdict:null,meetings:[{date:'2026-12-23',meeting:'2026-12-23 Randwick Race 1-8',races:[{race:'1',horses:[horse]}]}]}});
  api.showTrial('au');
  assert.deepEqual(Array.from(api.getTrialStateForTest()), ['horses','trial']);
  const html = api.renderTrialModel();
  assert.match(html,/試驗・唔入分・未證實/);
  assert.match(html,/25\.0%/); assert.match(html,/61\.0%/);
  assert.doesNotMatch(html, /100\.0%<\/strong><small>合併獨贏/);
  assert.match(html,/贏機率/); assert.match(html,/入位機率/);
  assert.doesNotMatch(html,/首選唔同/);
  const noOld = structuredClone(horse); noOld.rank_engine = null;
  const noOldApi = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,au_trial_model:{meetings:[{date:'2026-12-23',meeting:'Randwick',races:[{race:'1',horses:[noOld]}]}]}});
  noOldApi.showTrial('au'); assert.doesNotMatch(noOldApi.renderTrialModel(), /首選唔同/);
  assert.match(html,/0\/2000/); assert.match(html,/漏 <strong>2<\/strong> 場/);
  assert.match(html,/&lt;script&gt;bad&lt;\/script&gt;/); assert.doesNotMatch(html,/<script>bad<\/script>/);
  const emptyApi = loadTemplateFunctions();
  emptyApi.showTrial('au');
  assert.match(emptyApi.renderTrialModel(),/等第一個賽日封存/);
  const errApi = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,au_trial_model:{status:'unavailable'}});
  errApi.showTrial('au');
  assert.match(errApi.renderTrialModel(),/暫時讀唔到資料/);
});

test('QP banker parlay binds every leg to the current field', () => {
  const { renderParlayPreview } = loadTemplateFunctions();
  const names = n => [1,2,3,4,5,6,7].map(i => ({horse_number:i, rank:i === n ? 1 : i === 1 ? n : i, horse_name:`馬${n}${i}`}));
  const races = [2,4,9].map(n => ({race_number:n, start_time:Date.parse('2026-12-23T11:00:00Z')/1000, horses:names(n === 9 ? 6 : n)}));
  const leg = (race,number) => ({race, banker:number, legs:[number === 3 ? 5 : 3, 7], start_at:'2026-12-23T11:00:00+00:00', field:names(number).slice().sort((a,b) => a.rank-b.rank).map(h => [h.horse_number,h.horse_name]), qp:[.22,.18], any:.33});
  const meeting = {region:'hkjc', parlay_preview:{method:'qp_banker_2_3', lines:20, p_one:.937, p_return:.648, p_three:.216, legs:[leg(2,2),leg(4,4),leg(9,6)]}};
  const now = Date.parse('2026-12-23T09:00:00Z');
  const html = renderParlayPreview(meeting, races, now);
  assert.match(html, /2 關 12 注＋3 關 8 注/);
  assert.equal((html.match(/<small>膽<\/small>/g) || []).length, 3);
  assert.equal((html.match(/<small>腳<\/small>/g) || []).length, 6);
  assert.match(html, /<b>22\.0%<\/b><small>同膽一齊入前三/);
  assert.doesNotMatch(html, /\$56/);
  assert.match(html, /唔係投注建議/);
  assert.match(html, /<b>93\.7%<\/b><small>至少一場有中/);
  assert.match(html, /<b>64\.8%<\/b><small>至少兩場有中/);
  assert.match(html, /<b>21\.6%<\/b><small>三場都有中/);
  assert.match(html, /尚未重新驗證/);
  assert.match(html, /未核實馬會收唔收/);
  // 文案跟後端寫嘅實際評分來源（ticket_display.attach_tickets）；證明唔到就唔聲稱合併
  assert.doesNotMatch(html, /已合併試驗模型/);
  assert.match(renderParlayPreview({...meeting, parlay_preview:{...meeting.parlay_preview, score_source:'blend'}}, races, now), /機率用已合併試驗模型嘅數/);
  const engine = renderParlayPreview({...meeting, parlay_preview:{...meeting.parlay_preview, score_source:'engine'}}, races, now);
  assert.match(engine, /機率用原有模型嘅數/); assert.doesNotMatch(engine, /已合併試驗模型/);
  assert.match(html, /第 9 場/);
  assert.doesNotMatch(html, /已開跑|undefined|NaN/);
  assert.match(renderParlayPreview(meeting, races, now + 86400000), /首關已開跑/);
  for (const edit of [r => r[0].horses[1].withdrawn = true, r => r[1].horses[3].horse_name = '後補', r => r[2].horses.pop(), r => r[0].horses[1].rank = 2,
      r => r[1].horses[6].horse_name = '後補', r => r[1].start_time -= 3600, r => r[0].abandoned = true]) {
    const changed = structuredClone(races); edit(changed);
    assert.doesNotMatch(renderParlayPreview(meeting, changed, now), /共 \$20/);
  }
  for (const edit of [l => l.legs = [l.banker, 7], l => l.qp = [.2], l => l.any = 0, l => l.legs[1] = l.legs[0]]) {
    const bad = structuredClone(meeting); edit(bad.parlay_preview.legs[0]);
    assert.equal(renderParlayPreview(bad, races, now), '');
  }
  const late = structuredClone(races); late[0].late_scratched = ['2'];
  assert.doesNotMatch(renderParlayPreview(meeting, late, now), /共 \$20/);
  const malformed = structuredClone(meeting); malformed.parlay_preview.legs[0].field[0] = null;
  assert.doesNotThrow(() => renderParlayPreview(malformed, races, now));
  const old = structuredClone(meeting); delete old.parlay_preview.p_one;
  assert.equal(renderParlayPreview(old, races, now), '');
  const stranger = structuredClone(meeting); stranger.parlay_preview.legs[0].legs[1] = 12;
  assert.match(renderParlayPreview(stranger, races, now), /過關名單或者排名有變/);
  assert.equal(renderParlayPreview({region:'hkjc'}, races, now), '');
  // 舊快照仲係 Each Way 過關：未開跑就講聲等更新，唔好靜靜唔見咗；過咗就唔提
  const each = structuredClone(meeting); each.parlay_preview.method = 'each_way_2_3';
  assert.match(renderParlayPreview(each, races, now), /過關已改做位置 Q/);
  assert.equal(renderParlayPreview(each, races, now + 86400000), '');
});

test('Ticket card opens one pool at a time and keeps the notes folded', () => {
  const { renderTicketPreview } = loadTemplateFunctions();
  const race = fixedTicketForTest();
  race.ticket_preview.pools.QP = {rows: race.ticket_preview.pools.Q.rows};
  const html = renderTicketPreview(race, Date.parse('2026-12-19T01:00:05Z'));
  assert.equal((html.match(/wc-pool--on/g) || []).length, 1);
  assert.equal((html.match(/aria-pressed="true"/g) || []).length, 1);
  assert.match(html, /wc-pool wc-pool--on" data-pool="Q"/);
  assert.match(html, /<details class="wc-note"><summary>點樣揀、點樣睇<\/summary>/);
  delete race.ticket_preview.pools.QP; delete race.ticket_preview.pools.Trifecta;
  assert.doesNotMatch(renderTicketPreview(race, Date.parse('2026-12-19T01:00:05Z')), /wc-pool-tabs/);
});

test('dimension check card lists each dimension, escapes text, and disappears when empty', () => {
  const v = {best: 0.61, lo: 0.49, hi: 0.74};
  const learning_board = {generated_at: new Date().toISOString(), domains: {hkjc: {label: '香港', days: []}},
    dimension_check: {generated_at: '2026-12-23T01:00:00+00:00', date_from: '2020-09-06', date_to: '2024-07-14', races: 3323,
      dimensions: [{label: '狀態<script>', conclusion: '比重可能偏重', multiplier: v, venue: {best: {跑馬地: v}}}, {label: '晨操', conclusion: '查唔到'}]}};
  let html = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA, learning_board}).renderLearningBoard();
  assert.match(html, /逐個維度體檢/);
  assert.match(html, /未入分/);
  assert.match(html, /跑馬地：0\.61 倍（0\.49–0\.74）/);
  assert.match(html, /<b>晨操<\/b>：查唔到/);
  assert.doesNotMatch(html, /<script>/);
  assert.doesNotMatch(html, /每日深入查/);
  learning_board.dimension_check.daily = [{label: '檔位<script>', conclusion: '五條問題都未證實有得改善', finished: '2026-12-24T09:00:00+11:00', total: 8},
    {platform: '澳洲馬', label: '騎練訊號', conclusion: '有線索（比重），未確認', finished: '2026-12-24T10:00:00+11:00', total: 9}];
  html = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA, learning_board}).renderLearningBoard();
  assert.match(html, /香港馬・每日深入查[\s\S]*1\/8 個維度[\s\S]*未證實有得改善 <small>2026-12-24[\s\S]*澳洲馬・每日深入查[\s\S]*1\/9 個維度[\s\S]*騎練訊號/);
  assert.doesNotMatch(html, /<script>/);
  learning_board.dimension_check = {dimensions: [], daily: learning_board.dimension_check.daily};
  html = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA, learning_board}).renderLearningBoard();
  assert.match(html, /每日深入查/);
  assert.doesNotMatch(html, /undefined/);
  learning_board.dimension_check = null;
  html = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA, learning_board}).renderLearningBoard();
  assert.doesNotMatch(html, /維度體檢/);
});


test('forward board separates stopped tests from stop recommendations', () => {
  const tests = [{key:'closed', label:'已停測試', status:'stop'},
                 {key:'advice', label:'建議測試', status:'stop', verdict:'REJECT'}];
  const api = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA, forward_board:{domains:{nba:{tests}}, summary:{}}});
  const html = api.renderForwardBoard();
  assert.match(api.fbCardHtml(tests[0]), /已停/);
  assert.match(api.fbCardHtml(tests[1]), /建議停/);
  assert.match(html, /NBA <small>1<\/small>/);
  assert.ok(html.indexOf('建議測試') < html.indexOf('已判／已停'));
  assert.ok(html.indexOf('已停測試') > html.indexOf('已判／已停'));
});

test("完整分析: a card only looks up its own version and its own horse", async () => {
  const meeting = { date: "2026-12-26", venue: "ShaTin", region: "hkjc" };
  const horse = { horse_number: 1, horse_name: "馬甲" };
  const api = loadTemplateFunctions({ ...EMPTY_DASHBOARD_DATA, meetings: [meeting],
    races: { "2026-12-26|ShaTin": { analysis_file: "2026-12-26-shatin.aaaa", races_by_analyst: { Kelvin: [{ race_number: 1, horses: [horse] }] } } } });
  api.setMeetingForTest(meeting);
  const ref = api.analysisRefFor("Kelvin", 1, horse);
  assert.equal(ref.key, "Kelvin|1|1|馬甲");
  const urls = [];
  api.setFetchForTest(async (url) => { urls.push(url); return new Response(JSON.stringify({ "Kelvin|1|1|馬乙": "乙" })); });
  const bundle = await api.loadAnalysisBundle(ref.file);
  assert.deepEqual(urls, ["analysis/2026-12-26-shatin.aaaa.json"]);
  assert.equal(bundle[ref.key], undefined);
  // 冇 bundle 名（舊快照、測試資料）就冇得載入，唔可以靠場次名估。
  const old = loadTemplateFunctions({ ...EMPTY_DASHBOARD_DATA, meetings: [meeting], races: { "2026-12-26|ShaTin": { races_by_analyst: {} } } });
  old.setMeetingForTest(meeting);
  assert.equal(old.analysisRefFor("Kelvin", 1, horse), null);
});

function loadServiceWorker(network, failPut = false) {
  const store = new Map();
  const key = (req) => new URL(typeof req === "string" ? req : req.url, "https://site.test/").href;
  const cache = {
    match: async (req) => store.get(key(req))?.clone(),
    put: async (req, res) => { if (failPut) throw new Error("quota"); store.set(key(req), res); },
    delete: async (req) => store.delete(key(req)),
    keys: async () => [...store.keys()].map((url) => ({ url })),
  };
  const handlers = {};
  vm.runInNewContext(fs.readFileSync(new URL("../pwa/sw.js", import.meta.url), "utf8"), {
    URL, Response, Promise, fetch: async (req) => network(key(req)),
    caches: { open: async () => cache, match: cache.match },
    self: { location: { origin: "https://site.test" }, addEventListener: (type, fn) => { handlers[type] = fn; } },
  });
  return { store, get: async (path) => {
    let answer;
    handlers.fetch({ request: { url: `https://site.test${path}`, method: "GET", mode: "cors" }, respondWith: (p) => { answer = p; }, waitUntil: () => {} });
    return answer;
  } };
}

test("service worker never answers one analysis version with another", async () => {
  let online = true;
  const files = { "/analysis/2026-12-26-shatin.aaaa.json": "甲", "/analysis/2026-12-26-shatin.bbbb.json": "乙", "/analysis/2026-12-26-other.cccc.json": "丙" };
  const sw = loadServiceWorker((url) => {
    if (!online) throw new Error("offline");
    const body = files[new URL(url).pathname];
    return body ? new Response(JSON.stringify(body), { headers: { "content-type": "application/json" } })
      : new Response("<html></html>", { headers: { "content-type": "text/html" } });      // Pages 對唔存在檔案會回首頁
  });
  assert.equal(await (await sw.get("/analysis/2026-12-26-shatin.aaaa.json")).json(), "甲");
  await sw.get("/analysis/2026-12-26-other.cccc.json");
  online = false;
  assert.equal(await (await sw.get("/analysis/2026-12-26-shatin.aaaa.json")).json(), "甲");
  assert.equal((await sw.get("/analysis/2026-12-26-shatin.bbbb.json")).status, 504);
  online = true;
  assert.equal(await (await sw.get("/analysis/2026-12-26-shatin.bbbb.json")).json(), "乙");
  await sw.get("/analysis/2026-12-26-shatin.dddd.json");
  // 每個場次只留最新一份；首頁 HTML 唔可以當分析存低；其他場次唔受影響。
  assert.deepEqual([...sw.store.keys()].map((u) => new URL(u).pathname).sort(),
    ["/analysis/2026-12-26-other.cccc.json", "/analysis/2026-12-26-shatin.bbbb.json"]);
});


test("analysis failure opens a message and waits for a manual retry", async () => {
  const api = loadTemplateFunctions();
  let count = 0;
  api.setFetchForTest(async () => { count++; return new Response('{}', {status: 404}); });
  const classes = new Set(['expand-animate--collapsed']);
  const panel = {innerHTML: '', scrollHeight: 100, style: {}, classList: {contains: x => classes.has(x), remove: x => classes.delete(x), add: x => classes.add(x)}};
  const btn = {dataset: {analysisLazy: '1'}, classList: {add() {}, remove() {}}, setAttribute() {}, querySelector: () => null};
  api.setElementForTest(panel);
  api.setLazyForTest('card', {file: 'test', key: 'horse', rows: []});
  api.toggleCard('card', btn);
  await new Promise(resolve => setTimeout(resolve, 30));
  assert.equal(count, 1);
  assert.match(panel.innerHTML, /載入唔到/);
  assert.equal(classes.has('expand-animate--collapsed'), false);
});

test("service worker returns successful network response when cache put fails", async () => {
  const sw = loadServiceWorker(() => new Response('{"ok":true}', {headers: {'content-type': 'application/json'}}), true);
  const response = await sw.get('/analysis/card.aaaa.json');
  assert.equal(response.status, 200);
  assert.equal((await response.json()).ok, true);
});

test('concurrent analysis versions retain an offline copy', async () => {
  let online = true;
  const sw = loadServiceWorker((url) => {
    if (!online) throw new Error('offline');
    return new Response(JSON.stringify(new URL(url).pathname), {headers: {'content-type': 'application/json'}});
  });
  const paths = ['/analysis/card.aaaa.json', '/analysis/card.bbbb.json'];
  assert.deepEqual((await Promise.all(paths.map(p => sw.get(p)))).map(r => r.status), [200, 200]);
  online = false;
  const statuses = (await Promise.all(paths.map(p => sw.get(p)))).map(r => r.status);
  assert.ok(statuses.includes(200));
});


test('dimension load can retry after an offline failure', async () => {
  const api = loadTemplateFunctions();
  let calls = 0;
  api.setFetchForTest(async () => { calls++; return calls === 1 ? new Response('{}', {status: 404}) : new Response(JSON.stringify({horse: '分析'})); });
  api.setLazyForTest('card', {file: 'retry', key: 'horse', rows: []});
  const body = {hidden: true, dataset: {}, innerHTML: ''};
  const row = {dataset: {dim: '狀態'}, setAttribute() {}, classList: {add() {}, remove() {}}, closest: () => null};
  api.setElementForTest(body);
  await api.toggleDimRow('card', 'body', row);
  await api.toggleDimRow('card', 'body', row);
  await api.toggleDimRow('card', 'body', row);
  assert.equal(calls, 2);
});

test('HKJC odds clock identifies its timezone', () => {
  const api = loadTemplateFunctions();
  api.HKJC_RANKING_CACHE['clock'] = {horses: [{horse_number: 1, horse_name: '甲', ability_score: 80, market_win_odds: 3.5, market_odds_captured_at: '2026-11-18T11:15:00+11:00'}], analysis: {}};
  assert.match(api.renderHkjcRanking('clock'), /08:15.*香港/);
});

test('NBA 核銷 Bet Return 精選顯示核銷並排除統計及連結', () => {
 const leg={player:'Tester',team:'BOS',market:'pts',ou_line:25.5,side:'over',price:2,p_model:.6,p_fair:.5};
 for (const state of ['pending','won']) {
  const pick={day:'2026-12-23',game_tag:'BOS_LAL',state,written_off:true,profit:4,price:5,p_win:.2,p_one_miss:.4,ev:0,ev_return:.2,source:'ou',legs:[leg]};
  const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],featured_records:[],bet_return_picks:[pick]}}}}});
  api.setNowForTest(Date.parse('2026-12-22T13:00:00Z'));
  const html=api.renderSportsWorkspace('nba');
  const section=html.slice(html.indexOf('🎁 Bet Return 精選（紙上）'),html.indexOf('舊版 SGM（里程碑）'));
  assert.match(section,/已核銷/); assert.match(section,/0 注已結算/); assert.doesNotMatch(section,/WON|sportsbet\.com\.au/);
 }
});

test('Bet Return 舊紀錄已核銷時不提供投注連結',()=>{
 const pick={platform:'Sportsbet',leg_count:3,game_tag:'A_B',state:'pending',written_off:true,legs:[]};
 const tracking={status:'valid',records:[],featured_records:[],bet_return_days:[{target_date:'2026-01-01',picks:[pick]}]};
 const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking}}}});
 const html=api.renderSportsWorkspace('nba');
 const section=html.slice(html.indexOf('Bet Return SGM（紙上盤）'),html.indexOf('Bet Return SGM（紙上盤）')+15000);
 assert.match(section,/已核銷/); assert.doesNotMatch(section,/sportsbet\.com\.au|ladbrokes\.com\.au/);
});

test('fallback ranking keeps modern score visible and preserves report order on tied legacy scores', () => {
  const api = loadTemplateFunctions();
  const report = `**📊 全場綜合戰力排名**\n\n| 排名 | 馬號 | 馬名 | 9D正式分 | Grade |\n|---:|---:|---|---:|---|\n| 1 | 2 | 馬乙 | 75.9 | A |\n| 2 | 1 | 馬甲 | 75.9 | B |`;
  const horses = [1, 2].map(horse_number => ({horse_number, ability_score: 75.9, analysis_summary: {tags: {note: []}}}));
  const html = api.renderBattlefieldOverview(report, horses, null, {race_number: 1});
  assert.match(html, /<th>9D正式分<\/th>/);
  assert.match(html, /馬乙[\s\S]*75\.9[\s\S]*馬甲[\s\S]*75\.9/);
  assert.match(html, />A</);
  assert.match(html, />B</);
});

// 簡化 CSS 層疊（I210）：冇瀏覽器，喺度計某個元素喺某個闊度最終用邊個值。
// 只認 class／tag、空格同 >；:hover、::before、+、[attr] 唔會套落靜止嘅行，直接跳過。
function templateCssRules() {
  const html = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  // hkjc-insights 個 <style> 冇收尾，下一個 <style> 開頭變咗 CSS 文字；剷走佢先拆
  const css = [...html.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)]
    .map((m) => m[1].replace(/<style[^>]*>/g, "")).join("\n").replace(/\/\*[\s\S]*?\*\//g, "");
  const rules = [];
  const walk = (text, media) => {
    for (let i = 0; i < text.length;) {
      const open = text.indexOf("{", i);
      if (open < 0) break;
      const prelude = text.slice(i, open).trim();
      let depth = 1, j = open + 1;
      for (; depth && j < text.length; j++) depth += text[j] === "{" ? 1 : text[j] === "}" ? -1 : 0;
      const body = text.slice(open + 1, j - 1);
      if (prelude.startsWith("@media")) walk(body, [...media, prelude.slice(6)]);
      else if (prelude.startsWith("@supports")) walk(body, media);
      else if (!prelude.startsWith("@")) rules.push({ selectors: prelude.split(","), body, media });
      i = j;
    }
  };
  walk(css, []);
  return rules;
}
const mediaApplies = (query, width) => query.split(",").some((part) => !/\bprint\b/.test(part)
  && [...part.matchAll(/\(([^)]+)\)/g)].map((m) => m[1].replace(/\s+/g, "")).every((f) => {
    const m = f.match(/^(max|min)-width:([\d.]+)px$/);
    if (m) return m[1] === "max" ? width <= Number(m[2]) : width >= Number(m[2]);
    if (f === "pointer:coarse" || f === "hover:none") return width <= 768;
    if (f === "pointer:fine" || f === "hover:hover") return width > 768;
    return false;   // reduced-motion 之類同版面無關
  }));
function parseSelector(text) {
  if (/[:()[\]+~*#]/.test(text)) return null;
  const seq = [];
  let comb = " ";
  for (const part of text.trim().replace(/\s*>\s*/g, " > ").split(/\s+/)) {
    if (part === ">") { comb = ">"; continue; }
    const m = part.match(/^([a-z][a-z0-9]*)?((?:\.[\w-]+)*)$/i);
    if (!m || (!m[1] && !m[2])) return null;
    seq.push({ comb, tag: m[1] || null, cls: m[2].split(".").filter(Boolean) });
    comb = " ";
  }
  return seq.length ? seq : null;
}
function selectorMatches(seq, chain, si = seq.length - 1, ei = chain.length - 1) {
  const c = seq[si], el = chain[ei];
  if ((c.tag && c.tag !== el.tag) || !c.cls.every((k) => el.cls.includes(k))) return false;
  if (si === 0) return true;
  if (c.comb === ">") return ei > 0 && selectorMatches(seq, chain, si - 1, ei - 1);
  for (let k = ei - 1; k >= 0; k--) if (selectorMatches(seq, chain, si - 1, k)) return true;
  return false;
}
function computedStyle(rules, chain, width, prop) {
  let best = null;
  rules.forEach((rule, order) => {
    if (!rule.media.every((q) => mediaApplies(q, width))) return;
    const spec = Math.max(-1, ...rule.selectors.map(parseSelector).filter((s) => s && selectorMatches(s, chain))
      .map((s) => s.reduce((acc, c) => acc + c.cls.length * 100 + (c.tag ? 1 : 0), 0)));
    if (spec < 0) return;
    for (const decl of rule.body.split(";")) {
      const k = decl.indexOf(":");
      if (k < 0) continue;
      const name = decl.slice(0, k).trim();
      const raw = decl.slice(k + 1).trim();
      const important = /!important$/.test(raw) ? 1 : 0;
      const value = raw.replace(/\s*!important$/, "");
      const v = name === prop ? value
        : prop === "margin-top" && name === "margin" ? value.split(/\s+/)[0]
        : prop === "grid-row-start" && name === "grid-row" ? value.split("/")[0].trim() : null;
      if (v == null) continue;
      const rank = [important, spec, order];
      const wins = !best || rank[0] > best.rank[0] || (rank[0] === best.rank[0]
        && (rank[1] > best.rank[1] || (rank[1] === best.rank[1] && rank[2] >= best.rank[2])));
      if (wins) best = { v, rank };
    }
  });
  return best ? best.v : null;
}

test("維度行 390px／1440px：「參考 · 不入排名」同下面一句分開兩行，唔疊字（I210）", () => {
  const { renderHorseCard } = loadTemplateFunctions();
  const html = renderHorseCard({
    horse_number: 1, horse_name: "禾道威", raw_text: "#### 📝 重點\n**第1／12｜87.6 A+**",
    dimension_details: [
      { name: "騎練訊號", score: 86.3, weight_pct: 33, impact: 4.1, ranking_weighted: true, symbol: "✅✅" },
      { name: "晨操狀態", score: 56.1, ranking_weighted: false, symbol: "➖" },
    ],
    analysis_summary: { dims: [{ key: "trackwork", label: "晨操狀態", text: "近21日快操3課；操練放緩" }] },
  }, 1, {}, null);
  // 下面個祖先鏈要同 render 出嚟嘅 markup 一致（香港、澳洲馬卡共用 renderDimensionStrip）
  assert.match(html, /<div class="dim-strip">[\s\S]*<div class="dim-item dim-item--neu"><div class="dim-row dim-row--toggle" data-dim="晨操狀態"[^>]*><span class="dim-row__name"[^>]*>晨操狀態<\/span><span class="dim-row__score"[^>]*>56\.1<\/span><span class="dim-row__track dim-row__track--ref">參考 · 不入排名<\/span><span class="dim-row__meta"><\/span><span class="dim-row__tone dim-row__tone--neu">中性<span class="dim-row__chevron"[^>]*>⌄<\/span><\/span><span class="dim-row__brief">近21日快操3課；操練放緩<\/span><\/div>/);
  assert.match(html, /^<div class="horse-card[ "][\s\S]*<div class="horse-card__body"><div class="horse-card__details">[\s\S]*<div class="dim-strip">/);

  const rules = templateCssRules();
  const up = [["div", "horse-card"], ["div", "horse-card__body"], ["div", "horse-card__details"], ["div", "dim-strip"],
    ["div", "dim-item dim-item--neu"], ["div", "dim-row dim-row--toggle"]];
  const el = (cls) => [...up, ["span", cls]].map(([tag, c]) => ({ tag, cls: c.split(" ") }));
  const ref = el("dim-row__track dim-row__track--ref"), bar = el("dim-row__track"), brief = el("dim-row__brief");
  // 手機：名＋分一行、條／參考字一行、一句自己一行；電腦：五欄一行、一句喺下一行（null = 自動排第 1 行）
  const rows = { 390: ["2", "2", "3"], 1440: [null, null, "2"] };
  for (const width of [390, 1440]) {
    const at = (chain, prop) => computedStyle(rules, chain, width, prop);
    assert.equal(at(ref, "height"), "auto", `${width}px：參考字唔准塞入固定高度條，否則會溢出壓住下面一句`);
    assert.deepEqual([at(ref, "grid-row-start"), at(bar, "grid-row-start"), at(brief, "grid-row-start")], rows[width], `${width}px 行位`);
    assert.doesNotMatch(String(at(brief, "margin-top")), /^-/, `${width}px：一句唔准用負 margin 向上縮`);
    assert.doesNotMatch(String(at(ref, "position")), /absolute|fixed/, `${width}px：參考字唔准脫離排版`);
  }
  assert.equal(computedStyle(rules, brief, 390, "grid-column"), "1 / -1");
});

// 12-27：hkjc-insights 個 <style> 曾經冇收尾，瀏覽器會靜靜丟走下一塊第一條規則
test('static_template 每個 <style> 都有收尾，冇互相套住', () => {
  const html = fs.readFileSync(new URL("../static_template.html", import.meta.url), "utf8");
  let open = 0;
  for (const m of html.matchAll(/<(\/?)style\b[^>]*>/g)) {
    open += m[1] ? -1 : 1;
    assert.ok(open === 0 || open === 1, m[0]);
  }
  assert.equal(open, 0);
});

test('AU confirmed empty candidates stay empty and original ranks remain visible', () => {
  const meeting = { date: '2026-12-27', venue: 'Kerang', region: 'au', analysts: ['Kelvin'] };
  const horses = [{horse_number: 2, horse_name: 'Densetsu', final_grade: 'A'}, {horse_number: 3, horse_name: 'Pride Of Galway', final_grade: 'B'}];
  const race = {race_number: 6, horses, top_picks: [{horse_number: 2, horse_name: 'Densetsu', rank: 3}, {horse_number: 3, horse_name: 'Pride Of Galway', rank: 4}]};
  const data = {meetings: [meeting], races: {'2026-12-27|Kerang': {meeting, races_by_analyst: {Kelvin: [race]}}}, consensus: {'2026-12-27|Kerang|6': {consensus: {consensus_horses: []}}}, roi: {}};
  let api = loadTemplateFunctions(data);
  assert.equal(api.getRaceBettingCandidates(meeting, 6, false).length, 0);
  const html = api.renderSingleAnalystView(race, 'Kelvin');
  assert.match(html, /rank-badge[^>]*>#3<\/div>/);
  assert.match(html, /rank-badge[^>]*>#4<\/div>/);
  data.consensus['2026-12-27|Kerang|6'].consensus.consensus_horses = [{horse_number: 2, horse_name: 'Densetsu'}];
  api = loadTemplateFunctions(data);
  assert.equal(api.getRaceBettingCandidates(meeting, 6, false)[0].horse_number, 2);
  delete data.consensus['2026-12-27|Kerang|6'];
  race.top_picks = [{horse_number: 2, horse_name: 'Densetsu', rank: 1}];
  api = loadTemplateFunctions(data);
  assert.equal(api.getRaceBettingCandidates(meeting, 6, false)[0].horse_number, 2);
});

test('NBA 今日表現（K178）：每類注只計自己，未結就補上個比賽日',()=>{
  const day='2099-01-02',prev='2099-01-01';
  const ou=(id,d,state,odds=1.8)=>({id,day:d,event_name:'A @ B',game_tag:'A_B',start_time_utc:'2099-01-02T00:00:00Z',odds,stake:1,tracking_kind:'featured',state,legs:[{player:'P',team:'A',market:'pts',stat:'PTS',ou_line:9.5,side:'over',price:odds,state}]});
  const load=(extra={})=>{const api=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{status:'valid',records:[],featured_records:[],...extra}}}}});return api;};
  const text=html=>html.replace(/<[^>]+>/g,' ').replace(/\s+/g,' ');
  const api=load();
  let s=text(api.nbaDayStrip([ou('a',day,'won'),ou('b',day,'lost'),ou('c',day,'pending'),ou('v',day,'void'),ou('p',prev,'won')],day,true));
  assert.match(s,/注數 3 已結 2 中 1 盈虧 −\$0\.20 待結 1/);assert.match(s,/1 注作廢，不計/);assert.doesNotMatch(s,/上個比賽日/);
  s=text(api.nbaDayStrip([ou('c',day,'pending'),ou('p',prev,'won'),ou('q',prev,'pending'),ou('o','2098-12-30','lost')],day,true));
  assert.match(s,/注數 1 已結 0 中 — 盈虧 — 待結 1/);assert.match(s,/上個比賽日 1\/1：1 注中 1 · \+\$0\.80 · 1 注待結/);
  // 退注單：失一腳用已結算 profit，唔當輸清
  s=text(api.nbaDayStrip([{day,state:'one_miss',profit:-0.3},{day,state:'lost',profit:-1}],day));
  assert.match(s,/已結 2 中 0 盈虧 −\$1\.30/);
  assert.match(text(api.nbaDayStrip([],day)),/注數 0 已結 0/);
  assert.match(text(api.nbaDayStrip([{day,state:'lost',profit:null}],day)), /已結 0/);
  assert.doesNotThrow(() => api.nbaDayStrip([{day:'2026-13-40',state:'won',profit:1}],day));
  assert.match(load({status:'missing'}).nbaDayStrip([],day),/資料未能讀取/);
  // 聽日嘅單唔可以叫「今日」；舊資料要講明，唔可以當今日冇注
  const today=new Intl.DateTimeFormat('en-CA',{timeZone:'Australia/Sydney'}).format(new Date());
  assert.match(text(api.nbaDayStrip([],today)),/^ ?今日表現/);assert.doesNotMatch(text(api.nbaDayStrip([],today)),/資料未更新/);
  assert.match(text(api.nbaDayStrip([],day)),/^ ?下個比賽日表現/);
  assert.match(text(load({status:'stale'}).nbaDayStrip([],today)),/資料未更新，呢度係上次已保存嘅紀錄/);
});

test('NBA impossible dates do not roll over', () => {
  const api = loadTemplateFunctions();
  assert.equal(api.nbaShortDate('2026-02-30'), '日期待核實');
});


test("borrowed calibration stops promising updates at start", () => {
  const {renderTicketPreview} = loadTemplateFunctions();
  const race = fixedTicketForTest();
  race.ticket_preview.borrowed_fit_day = "2026-12-18";
  const start = Date.parse(race.ticket_preview.start_at);
  assert.match(renderTicketPreview(race, start - 1), /計好會自動更新/);
  assert.doesNotMatch(renderTicketPreview(race, start), /計好會自動更新/);
  assert.match(renderTicketPreview(race, start), /12 月 18 日/);
});

test('HK trial ranking excludes verified withdrawn results', () => {
  const day = '2099-01-01', m = {date:day,region:'hkjc',venue:'ShaTin'};
  const race = {race_number:1,horses:[1,2].map(n => ({horse_number:n,horse_name:`馬${n}`}))};
  const data = {...EMPTY_DASHBOARD_DATA,meetings:[m],races:{[day+'|ShaTin']:{meeting:m,races_by_analyst:{Kelvin:[race]}}},hkjc_trial_model:{meetings:[{date:day,meeting:'ShaTin',races:[{race:'1',horses:[{no:'1',name:'馬1',rank_blend:1,rank_new:1,rank_current:1,result_pos:'WV'},{no:'2',name:'馬2',rank_blend:2,rank_new:2,rank_current:2,result_pos:'1'}]}]}]}};
  const html = loadTemplateFunctions(data).renderTrialModel();
  assert.match(html, /已退出：1 馬1/);
  assert.match(html, /trial-rank">1<[^]*2 馬2/);
});

test('trial field expansion has a visible arrow for both regions', () => {
  const horses = Array.from({length: 6}, (_, i) => ({no:String(i+1), name:`Horse ${i+1}`, rank_mix:i+1, rank_engine:i+1, rank_tabicl:i+1, mix_p:1/6, p_win:1/6, p_top3:.5, rank_blend:i+1, rank_current:i+1, rank_new:i+1, p:1/6}));
  for (const region of ['au', 'hkjc']) {
    const feed = {meetings:[{date:'2099-01-01', meeting:'Test', races:[{race:'1', horses}]}]};
    const app = loadTemplateFunctions({...EMPTY_DASHBOARD_DATA, [region === 'au' ? 'au_trial_model' : 'hkjc_trial_model']:feed});
    app.showTrial(region);
    assert.match(app.renderTrialModel(), /展開睇全場 6 匹\s*<span[^>]*>[^<]*[▾▼]/);
  }
});

test('tennis shadow progress reports failed dispute checks without inventing zero', () => {
  const html = fs.readFileSync(new URL('../static_template.html', import.meta.url), 'utf8');
  const source = html.slice(html.indexOf('function tennisShadowArms()'), html.indexOf('function renderTennisWorkspace()'));
  let arms = [];
  const render = new Function('tennisTrackingFeed', 'esc', source + '\nreturn tennisShadowArms;')(
    () => ({shadow_arms: arms}), value => String(value ?? '')
  );
  const arm = {name: 'cap3', label: 'cap3', experiment: 'test', target: 250};
  arms = [{...arm, shadow: {settled: 246}, real_same_dates: {}}];
  assert.match(render(), /246／250/);
  arms = [{...arm, shadow: {settled: 0}, real_same_dates: {}}];
  assert.match(render(), /0／250/);
  arms = [{...arm, error: 'dispute_check_unavailable', shadow: {}, real_same_dates: {}}];
  assert.match(render(), /賽果核對失敗/);
  assert.doesNotMatch(render(), /0／250/);
  assert.equal(render(), render());
  arms = [{...arm, error: 'dispute_check_unavailable', verdict: '保留', shadow: {settled: 250}, real_same_dates: {}}];
  assert.match(render(), /250／250/);
  assert.match(render(), /保留/);
});


test('NBA featured new base displays the trial, the official model and EV', () => {
  const day='2026-12-28';
  const row={id:'official',day,game_tag:'AAA_BBB',event_name:'AAA @ BBB',state:'pending',stake:1,
    odds:2,edge:.1,p_model:.6,p_fair:.5,ev:.2,official_source:'new_base',
    legs:[{player:'P',market:'pts',stat:'PTS',side:'over',ou_line:9.5,why:{p_new_base:.7,p_s4:.4}}]};
  const trial={day,label:'試上線・forward 監察中',tooltip:'比舊底準：−0.00063 [−0.00124,+0.00001]，未證明贏到莊家'};
  const render=(tab,active)=> {
    const pick=active?row:{...row,ev:undefined,legs:[{...row.legs[0],why:{p_s4:.4}}]};
    const tracking={status:'valid',records:[],featured_records:[pick],featured_trial:active?trial:undefined};
    const ui=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking}}}});
    ui.setNowForTest(Date.parse('2026-12-28T00:00:00Z'));
    ui.setSportsTabForTest(tab);
    return ui.renderSportsWorkspace('nba');
  };
  for(const tab of ['history','featured']){
    const html=render(tab,true);
    assert.match(html,/title="比舊底準：−0.00063 \[−0.00124,\+0.00001\]，未證明贏到莊家">試上線・forward 監察中/);
    assert.match(html,/模型 EV \+20%/);
    assert.match(html,/自己模型（唔睇賠率）<\/h5><p>大 9\.5 嘅機會係 <b>70%<\/b>/);
    assert.doesNotMatch(render(tab,false),/比舊底準|模型 EV/);
  }
});


test('NBA 精選 new_base_absence：用 L 原始機率、保留監察標籤、退回現行新底顯示原因', () => {
  const day='2026-12-31';
  const label='新模型＋傷停名單（試上線・監察中）', tooltip='按賽前傷停名單估隊友空出嘅上場時間';
  const used={id:'l',day,game_tag:'AAA_BBB',event_name:'AAA @ BBB',state:'pending',stake:1,
    odds:2,edge:.11,p_model:.61,p_fair:.5,ev:.22,official_source:'new_base_absence',
    legs:[{player:'P',market:'pts',stat:'PTS',side:'over',ou_line:9.5,
      why:{p_new_base_absence:.7,p_new_base:.55,p_s4:.34,p_official:.61,new_base_estimates:{pts:12,reb:3,ast:2,fg3m:1}}}]};
  const fallback={...used,id:'f',game_tag:'CCC_DDD',event_name:'CCC @ DDD',official_source:'new_base',
    legs:[{...used.legs[0],why:{p_new_base:.55,p_s4:.34,p_official:.58}}]};
  const reason='用緊現行新底（傷停名單過時：CCC）';
  const render=(tab,rows)=>{
    const tracking={status:'valid',records:[],featured_records:rows,featured_trial:{day,label,tooltip},
      featured_bases:{[day]:{AAA_BBB:{source:'new_base_absence',excluded_players:['Jordan Poole 預計上陣少於 15 分鐘，唔評']},CCC_DDD:{source:'new_base',absence_reason:reason}}}};
    const ui=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking}}}});
    ui.setNowForTest(Date.parse('2026-12-31T00:00:00Z'));
    ui.setSportsTabForTest(tab);
    return ui.renderSportsWorkspace('nba');
  };
  for(const tab of ['history','featured']){
    const only=render(tab,[used]);                      // 全日精選都用 L：監察標籤照出
    assert.match(only,new RegExp(`title="${tooltip}">${label.replace(/[()（）]/g,'.')}`));
    assert.match(only,/自己模型（唔睇賠率）<\/h5><p>大 9\.5 嘅機會係 <b>70%<\/b>/);
    assert.doesNotMatch(only,/嘅機會係 <b>34%|嘅機會係 <b>55%|參考・未用嚟揀腳/);
    assert.match(only,/用新模型＋傷停名單計/);
    assert.match(only,/Jordan Poole 預計上陣少於 15 分鐘，唔評/);
    assert.match(only,/leg-why-final">61%/);
    const both=render(tab,[used,fallback]);
    assert.match(both,/CCC@DDD 用緊現行新底（傷停名單過時：CCC）/);
    assert.match(both,/用新模型計；用緊現行新底（傷停名單過時：CCC）/);
  }
});


test('NBA 四項預計共用當晚數字，區分正式細盤同 SGM 參考', () => {
  const player='<Rookie> & Co.', estimates={pts:21.5,reb:7,ast:4,fg3m:0};
  const why={new_base_estimates:estimates,p_new_base:.62,p_official:.7,p_s4:.9,p_final:.81};
  const base={id:'f',day:'2026-12-29',game_tag:'BOS_NYK',event_name:'BOS @ NYK',
    state:'pending',stake:1,odds:2,edge:.1,p_model:.5,p_fair:.4};
  const leg={player,team:'BOS',stat:'3PM',market:'fg3m',side:'under',ou_line:1.5,why};
  const pick={...base,official_source:'new_base',legs:[leg]};
  const sgm={...base,legs:[{...leg,market:'pts',stat:'PTS',line:20}]};
  const ui=loadTemplateFunctions({...EMPTY_DASHBOARD_DATA,sports_feed:{sports:{nba:{tracking:{records:[sgm]}}}}});
  ui.setWidthForTest(390);
  const official=ui.nbaFeaturedSlips([pick]);
  assert.match(official,/用新模型計/);
  assert.match(official,/新模型預計：得分 21.5 · 籃板 7 · 助攻 4 · <b>三分 0<\/b>/);
  assert.match(official,/低過條線 1.5/);
  assert.match(official,/細 1.5 嘅機會係 <b>38%/);
  assert.match(official,/最終機率<\/h5><p><b class="leg-why-final">30%/);
  for(const scope of ['today','history']){
    const html=ui.nbaRenderBets(ui.nbaRecords(),scope);
    assert.match(html,/參考・未用嚟揀腳/);
    assert.match(html,/新模型預計：<b>得分 21.5<\/b> · 籃板 7 · 助攻 4 · 三分 0/);
    assert.match(html,/高過條線 1.5/);
    assert.match(html,/&lt;Rookie&gt; &amp; Co\./);
    assert.doesNotMatch(html,/<Rookie>|用新模型計/);
  }
  assert.match(official,/&lt;Rookie&gt; &amp; Co\./);
  assert.doesNotMatch(official,/<Rookie>/);
  const legacy=ui.nbaFeaturedSlips([{...pick,official_source:'legacy',legs:[{...leg,why:{p_s4:.9}}]}]);
  assert.match(legacy,/退回舊底：封存未有原因/);
  assert.doesNotMatch(legacy,/新模型預計：|用新模型計/);
  const incomplete=ui.nbaFeaturedSlips([{...pick,legs:[{...leg,why:{p_s4:.91}}]}]);
  assert.doesNotMatch(incomplete,/嘅機會係 <b>9%|leg-why-final">50%/);
  assert.match(incomplete,/② 自己模型（唔睇賠率）/);
  assert.match(incomplete,/⑤ 最終機率/);
  const off=ui.nbaFeaturedSlips([{...base,legs:[{...leg,why:{p_s4:.9}}]}]);
  assert.doesNotMatch(off,/新模型預計|用新模型計|今場新模型資料未齊/); // 換底之前嘅舊單冇呢個功能
  const contradictory=ui.nbaFeaturedSlips([{...pick,legs:[{...leg,why:{p_official:.91,new_base_unavailable:true}}]}]);
  assert.doesNotMatch(contradictory,/leg-why-final">9%|用現行公式/);
});


test('NBA SGM 同精選預計行喺 390px 可以換行', () => {
  const rules=templateCssRules();
  for(const parent of [{tag:'li',cls:['leg-item']},{tag:'article',cls:['ou-slip']}]){
    const chain=[parent,{tag:'p',cls:['nba-estimates']}];
    assert.equal(computedStyle(rules,chain,390,'white-space'),'normal');
    assert.equal(computedStyle(rules,chain,390,'overflow-wrap'),'anywhere');
    assert.equal(computedStyle(rules,chain,390,'font-size'),'var(--text-xs)');
    assert.equal(computedStyle(rules,chain,390,'min-width'),null);
  }
});

test("settled horse ROI excludes pending amounts across totals, groups and days", () => {
  const api = loadTemplateFunctions(roiFixture());
  const bet = {...roiFixture().roi.bets[2], horse_number: 99, stake: 10, status: "pending", net_profit: 500, payout: 600};
  const normal = api.getFilteredROI("2026/27");
  api.setRoiLedgerForTest([bet]);
  const mixed = api.getFilteredROI("2026/27");
  assert.equal(mixed.total_bets, normal.total_bets + 1);
  for (const key of ["roi_pct", "total_stake", "total_payout", "total_profit"]) assert.equal(mixed[key], normal[key]);
  assert.equal(mixed.daily_breakdown[0].stake, normal.daily_breakdown[0].stake);
  assert.equal(api.roiGroupStats(mixed.bets).roi, normal.roi_pct);
  assert.equal(api.roiGroupStats([bet]).roi, null);
});

for (const operation of ["pull", "push"]) {
  test("slow betting " + operation + " retains timeline edits for the next push", async () => {
    const api = loadTemplateFunctions();
    api.setMeetingForTest({date: "2026-12-31", venue: "A"});
    let reply;
    api.setFetchForTest(() => new Promise(resolve => { reply = resolve; }));
    const pending = operation === "pull" ? api.pullBettingStateFromCloud(false) : api.pushBettingStateToCloud();
    api.setBetState("2027-01-01", "B", 1, 3, {confirmed: true});
    api.saveBetStateMap("2027-01-01", "B");
    reply(Response.json(operation === "pull" ? {} : {success:true, state:{}}));
    await pending;
    let sent;
    api.setFetchForTest(async (_, opts) => {
      sent = JSON.parse(opts.body);
      return Response.json({success:true, state:sent});
    });
    assert.ok(await api.pushBettingStateToCloud());
    assert.equal(sent["bets_2027-01-01_B"]?.["bet|2027-01-01|B|1|3"]?.confirmed, true);
  });
}

test("repeat horse import identifies existing omitted records even when all were scratched", async () => {
  const meeting = {date:"2026-12-31", venue:"X", region:"au", analysts:["Kelvin","Heison"]};
  const key = meeting.date + "|" + meeting.venue;
  const data = {meetings:[meeting], races:{[key]:{races_by_analyst:{Kelvin:[{race_number:1}]}}},
    consensus:{[key+"|1"]:{consensus:{consensus_horses:[1,2].map(n => ({
      horse_number:n, horse_name:"horse"+n, is_top2_consensus:true}))}}},roi:{}};
  const api = loadTemplateFunctions(data);
  api.setMeetingForTest(meeting);
  let message;
  api.setAlertForTest(msg => { message = msg; });
  const ledger = {};
  api.setFetchForTest(async (url, opts) => {
    if (url === "/api/sync") return Response.json({success:true});
    if (opts.method === "POST") {
      for (const b of JSON.parse(opts.body)) ledger[key+"|1|"+b.horse_number] = b;
      return Response.json({success:true});
    }
    return Response.json(ledger);
  });
  for (const n of [1,2]) api.setBetState(meeting.date, meeting.venue, 1, n, {confirmed:true, odds:2});
  await api.commitBetsToDatabase();
  assert.equal(Object.keys(ledger).length, 2);
  for (const n of [1,2]) {
    api.setBetState(meeting.date, meeting.venue, 1, n, {confirmed:false,scratched:true});
    await api.commitBetsToDatabase();
    assert.ok(message.includes(n + " 條舊記錄"), message);
    assert.ok(message.includes("R1 #1"), message);
  }
});
