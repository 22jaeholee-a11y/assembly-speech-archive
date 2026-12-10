/* 의존성 없는 작은 스크립트: 목록 필터, 회의 발언자별 보기, 검색 페이지 ?q= 연동 */
(function () {
  // 1) 목록 필터: <input data-filter="#id"> → #id 안의 .item 중 텍스트가 일치하는 것만 표시
  document.querySelectorAll("input[data-filter]").forEach(function (inp) {
    var box = document.querySelector(inp.dataset.filter);
    if (!box) return;
    var items = Array.prototype.slice.call(box.querySelectorAll(".item"));
    var out = document.querySelector(inp.dataset.count || "");
    var texts = items.map(function (el) { return el.textContent.toLowerCase(); });
    function run() {
      var q = inp.value.trim().toLowerCase(), n = 0;
      items.forEach(function (el, i) {
        var ok = !q || texts[i].indexOf(q) !== -1;
        el.hidden = !ok;
        if (ok) n++;
      });
      if (out) out.textContent = q ? n + "건 일치" : items.length + "건";
    }
    inp.addEventListener("input", run);
    run();
  });

  // 2) 회의 페이지: 발언자 선택 → 해당 발언만 표시
  var sel = document.getElementById("spk-filter");
  if (sel) {
    var speeches = Array.prototype.slice.call(document.querySelectorAll(".speech[data-who]"));
    var info = document.getElementById("spk-count");
    sel.addEventListener("change", function () {
      var who = sel.value, n = 0;
      speeches.forEach(function (el) {
        var ok = !who || el.dataset.who === who;
        el.hidden = !ok;
        if (ok) n++;
      });
      if (info) info.textContent = who ? who + " 발언 " + n + "건 표시 중" : "";
    });
  }

  // 3) 사이드 패널(details): 넓은 화면(2단)에서는 펼치고, 좁은 화면에서는 접어서 본문이 먼저 보이게 한다
  var wide = window.matchMedia("(min-width:62rem)");
  function syncSide() {
    document.querySelectorAll(".side details[data-auto]").forEach(function (d) { d.open = window.__wide !== undefined ? window.__wide : wide.matches; });
  }
  syncSide();
  document.addEventListener("layoutchange", syncSide);
  if (wide.addEventListener) wide.addEventListener("change", syncSide); else if (wide.addListener) wide.addListener(syncSide);

  // 4) 검색 페이지: ?q=키워드 로 열면 검색창에 자동 입력
  var q = new URLSearchParams(location.search).get("q");
  if (q) {
    var t = setInterval(function () {
      var box = document.querySelector("#search input");
      if (box) {
        clearInterval(t);
        box.value = q;
        box.dispatchEvent(new Event("input", { bubbles: true }));
      }
    }, 150);
    setTimeout(function () { clearInterval(t); }, 6000);
  }
})();
