"use strict";

/*
  ЛЗ 9. Динамические компоненты и обработка пользовательских событий.
  Чистый JavaScript без библиотек. Каждый компонент находит свои элементы
  по data-атрибутам и подписывается на события: click, input, change,
  keydown, submit и pageshow. Без JavaScript страницы работают как раньше.
*/

document.addEventListener("DOMContentLoaded", function () {
  initDismissibleMessages();
  initDocumentFilter();
  initQuestionForm();
  initBusyForms();
  initFindingsFilter();
  initAutoSubmit();
});

/* 1. Уведомления: кнопка закрытия (click) и автоматическое скрытие (таймер) */
function initDismissibleMessages() {
  document.querySelectorAll(".messages .notice").forEach(function (notice) {
    var close = document.createElement("button");
    close.type = "button";
    close.className = "notice-close";
    close.setAttribute("aria-label", "Закрыть уведомление");
    close.textContent = "×";
    close.addEventListener("click", function () {
      notice.remove();
    });
    notice.classList.add("dismissible");
    notice.appendChild(close);

    // Сообщения об ошибках остаются на экране, успешные скрываются сами.
    if (!notice.classList.contains("error")) {
      setTimeout(function () {
        notice.remove();
      }, 6000);
    }
  });
}

/* 2. Быстрый фильтр документов: поле (input, keydown) и кнопки статусов (click) */
function initDocumentFilter() {
  var bar = document.querySelector("[data-doc-filter]");
  if (!bar) return;

  var input = bar.querySelector("input");
  var chips = bar.querySelector(".chips");
  var items = document.querySelectorAll("#doc-list .list-card");
  var empty = document.getElementById("doc-empty");
  var counter = document.getElementById("doc-count");
  var status = "all";

  bar.hidden = false;

  function apply() {
    var query = input.value.trim().toLowerCase();
    var visible = 0;
    items.forEach(function (item) {
      var matchTitle = item.dataset.title.indexOf(query) !== -1;
      var matchStatus = status === "all" || item.dataset.status === status;
      item.hidden = !(matchTitle && matchStatus);
      if (!item.hidden) visible += 1;
    });
    empty.hidden = visible !== 0;
    counter.textContent = visible === items.length ? items.length : visible + " из " + items.length;
  }

  input.addEventListener("input", apply);
  input.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      input.value = "";
      apply();
    }
  });
  chips.addEventListener("click", function (event) {
    var chip = event.target.closest("button[data-status]");
    if (!chip) return;
    status = chip.dataset.status;
    chips.querySelectorAll("button").forEach(function (button) {
      button.setAttribute("aria-pressed", button === chip ? "true" : "false");
    });
    apply();
  });
}

/* 3. Форма вопроса: счётчик символов (input) и отправка по Ctrl+Enter (keydown) */
function initQuestionForm() {
  var form = document.querySelector("[data-question-form]");
  if (!form) return;

  var textarea = form.querySelector("textarea");
  var button = form.querySelector("button[type=submit]");
  var locked = button.disabled || textarea.disabled; // нет подтверждённых документов
  var max = textarea.maxLength > 0 ? textarea.maxLength : 1000;

  var counter = document.createElement("p");
  counter.className = "char-counter";
  counter.setAttribute("aria-live", "polite");
  textarea.insertAdjacentElement("afterend", counter);

  function update() {
    var length = textarea.value.length;
    counter.textContent = length + " / " + max;
    counter.classList.toggle("warn", length >= max * 0.9 && length < max);
    counter.classList.toggle("limit", length >= max);
    if (!locked) button.disabled = textarea.value.trim() === "";
  }

  textarea.addEventListener("input", update);
  textarea.addEventListener("keydown", function (event) {
    if (event.ctrlKey && event.key === "Enter" && !button.disabled) {
      form.requestSubmit();
    }
  });
  update();
}

/* 4. Индикатор ожидания: форма с data-busy-text при отправке (submit) */
function initBusyForms() {
  var forms = document.querySelectorAll("form[data-busy-text]");

  forms.forEach(function (form) {
    form.addEventListener("submit", function () {
      var button = form.querySelector("button[type=submit]");
      if (!button || button.disabled) return;
      button.dataset.label = button.textContent;
      button.textContent = form.dataset.busyText;
      button.classList.add("busy");
      button.disabled = true;

      if (form.dataset.busyNote) {
        var note = document.createElement("div");
        note.className = "notice busy-note";
        note.setAttribute("role", "status");
        note.textContent = form.dataset.busyNote;
        document.querySelector(".page-heading").insertAdjacentElement("afterend", note);
      }
    });
  });

  // Кнопка «Назад» возвращает страницу из кэша: снимаем состояние ожидания.
  window.addEventListener("pageshow", function (event) {
    if (!event.persisted) return;
    forms.forEach(function (form) {
      var button = form.querySelector("button[type=submit]");
      if (button && button.dataset.label) {
        button.textContent = button.dataset.label;
        button.classList.remove("busy");
        button.disabled = false;
      }
    });
    document.querySelectorAll(".busy-note").forEach(function (note) {
      note.remove();
    });
  });
}

/* 5. Фильтр пунктов проверки по уровню риска: выпадающий список (change) */
function initFindingsFilter() {
  var bar = document.querySelector("[data-findings-filter]");
  if (!bar) return;

  var select = bar.querySelector("select");
  var items = document.querySelectorAll("#findings-list .finding");
  var empty = document.getElementById("findings-empty");
  var counter = document.getElementById("findings-count");

  bar.hidden = false;

  select.addEventListener("change", function () {
    var value = select.value;
    var visible = 0;
    items.forEach(function (item) {
      var severity = item.dataset.severity;
      var show = value === "all" || severity === value ||
        (value === "risk" && (severity === "high" || severity === "medium"));
      item.hidden = !show;
      if (show) visible += 1;
    });
    empty.hidden = visible !== 0;
    counter.textContent = visible === items.length ? items.length + " пунктов" : visible + " из " + items.length;
  });
}

/* 6. Список фильтра и сортировки применяется сразу после выбора (change) */
function initAutoSubmit() {
  document.querySelectorAll("select[data-autosubmit]").forEach(function (select) {
    select.addEventListener("change", function () {
      select.form.submit();
    });
  });
}
