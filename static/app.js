/* Lightweight helpers for low-end phones:
   - Live 18-minute payment edit countdown
   - Dynamic Cash vs Online Transaction ID & Screenshot slots
   - Dynamic compulsory Co-Resident fields based on entered count
   - Zero-reload live search & filtering on Owner & Admin pages
   - Strict JPG & PDF (<= 2 MB) file validation + JPEG compression
*/
(function () {
  var MAX_BYTES = 2 * 1024 * 1024; // 2 MB

  function pad(n) {
    return n < 10 ? "0" + n : String(n);
  }

  // 1. Authoritative deadline-based 18-minute countdown timers (E11)
  function tickCountdowns() {
    var nodes = document.querySelectorAll("[data-deadline-iso], [data-countdown-sec]");
    var nowMs = Date.now();
    nodes.forEach(function (el) {
      var deadlineAttr = el.getAttribute("data-deadline-iso");
      var deadlineMs = deadlineAttr ? Date.parse(deadlineAttr) : NaN;
      if (isNaN(deadlineMs)) {
        var initSec = parseInt(el.getAttribute("data-countdown-sec") || "0", 10);
        deadlineMs = nowMs + Math.max(0, initSec) * 1000;
        el.setAttribute("data-deadline-iso", new Date(deadlineMs).toISOString());
      }
      var sec = Math.max(0, Math.floor((deadlineMs - nowMs) / 1000));
      if (sec <= 0) {
        el.textContent = el.getAttribute("data-locked-text") || "Edit window closed";
        el.className = "badge badge-neutral";
        var targetId = el.getAttribute("data-edit-btn");
        if (targetId) {
          var btn = document.getElementById(targetId);
          if (btn) btn.style.display = "none";
        }
        return;
      }
      var m = Math.floor(sec / 60);
      var s = sec % 60;
      var prefix = el.getAttribute("data-prefix") || "";
      el.textContent = prefix + pad(m) + "m " + pad(s) + "s";
      if (sec <= 60) {
        el.style.borderColor = "#c5221f";
        el.style.color = "#c5221f";
      }
    });
  }
  if (document.querySelector("[data-deadline-iso], [data-countdown-sec]")) {
    tickCountdowns();
    setInterval(tickCountdowns, 1000);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) tickCountdowns(); });
    window.addEventListener("focus", tickCountdowns);
  }

  // 2. Payment Mode Toggle (Cash / unselected hides Txn ID + Screenshot; non-cash requires both)
  function syncPaymentMode(selectEl) {
    var targetId = selectEl.getAttribute("data-txn-target");
    var box = document.getElementById(targetId);
    if (!box) return;
    var val = selectEl.value || "";
    var hideTxn = val === "" || val === "cash";
    var txnInput = box.querySelector("[data-txn-id]");
    var ssInput = box.querySelector("[data-txn-ss]");
    var requireSs = selectEl.getAttribute("data-require-ss") !== "0";

    if (hideTxn) {
      box.style.display = "none";
      if (txnInput) { txnInput.required = false; txnInput.disabled = true; setFieldMissingState(txnInput, false); }
      if (ssInput) { ssInput.required = false; ssInput.disabled = true; setFieldMissingState(ssInput, false); setFileMessage(ssInput, "", false); }
    } else {
      box.style.display = "block";
      if (txnInput) { txnInput.disabled = false; txnInput.required = true; }
      if (ssInput) { ssInput.disabled = false; ssInput.required = requireSs; }
    }
    if (selectEl.form) updateFormSubmitState(selectEl.form);
  }

  document.querySelectorAll("select[data-txn-target]").forEach(function (sel) {
    syncPaymentMode(sel);
    sel.addEventListener("change", function () { syncPaymentMode(sel); });
  });

  // 3. Dynamic Co-Resident Builder on New Registration / Add Tenant (auto-opens on number)
  function createCoresidentCard(index, labels) {
    var div = document.createElement("div");
    div.className = "tenant-item";
    var optionsHtml = labels.types.map(function (pair) {
      return '<option value="' + pair[0] + '">' + pair[1] + '</option>';
    }).join("");
    var pfx = "cm_" + index + "_";

    div.innerHTML =
      '<div style="font-weight:800;margin-bottom:8px;color:#0b2545;">' + labels.heading + (index + 1) + '</div>' +
      '<div class="grid-3">' +
        '<div class="form-group"><label for="' + pfx + 'name">' + labels.name + '</label>' +
          '<input id="' + pfx + 'name" name="member_full_name" type="text" required></div>' +
        '<div class="form-group"><label for="' + pfx + 'rel">' + labels.rel + '</label>' +
          '<input id="' + pfx + 'rel" name="member_relation" type="text" required></div>' +
        '<div class="form-group"><label for="' + pfx + 'age">' + labels.age + '</label>' +
          '<input id="' + pfx + 'age" name="member_age" type="number" inputmode="numeric" pattern="[0-9]*" step="1" min="0" max="120" required></div>' +
      '</div>' +
      '<div class="grid-3">' +
        '<div class="form-group"><label for="' + pfx + 'idtype">' + labels.idType + '</label>' +
          '<select id="' + pfx + 'idtype" name="member_id_type" required>' + optionsHtml + '</select></div>' +
        '<div class="form-group"><label for="' + pfx + 'idnum">' + labels.idNum + '</label>' +
          '<input id="' + pfx + 'idnum" name="member_id_number" type="text" required></div>' +
        '<div class="form-group"><label for="' + pfx + 'idfile">' + labels.idFile + '</label>' +
          '<input id="' + pfx + 'idfile" name="member_id_file" type="file" accept=".jpg,.jpeg,.pdf,image/jpeg,application/pdf" required></div>' +
      '</div>';
    return div;
  }

  function renderCoresidentSlots(inputEl) {
    var containerId = inputEl.getAttribute("data-coresident-target");
    var container = document.getElementById(containerId);
    if (!container) return;

    var rawVal = String(inputEl.value || "").replace(/\D/g, "");
    var count = rawVal === "" ? 0 : parseInt(rawVal, 10);
    if (isNaN(count) || count < 0) count = 0;
    if (count > 20) { count = 20; inputEl.value = "20"; }

    var lang = document.documentElement.lang === "hi" ? "hi" : "en";
    var labels = lang === "hi" ? {
      heading: "साथ रहने वाला सदस्य #",
      name: "पूरा नाम *",
      rel: "रिश्ता (जैसे पत्नी, भाई, दोस्त) *",
      age: "उम्र *",
      idType: "पहचान पत्र का प्रकार *",
      idNum: "पहचान पत्र नंबर *",
      idFile: "पहचान पत्र अपलोड (JPG / PDF, अधिकतम 2 MB) *",
      types: [
        ["aadhaar", "आधार कार्ड"],
        ["voter_id", "वोटर आईडी"],
        ["pan", "पैन कार्ड"],
        ["driving_license", "ड्राइविंग लाइसेंस"],
        ["passport", "पासपोर्ट"],
        ["ration_card", "राशन कार्ड"],
        ["birth_certificate", "जन्म प्रमाण पत्र"],
        ["school_id", "स्कूल / कॉलेज आईडी"],
        ["other", "अन्य सरकारी पहचान पत्र"]
      ]
    } : {
      heading: "Person Living #",
      name: "Full Name *",
      rel: "Relation (e.g. Spouse, Brother, Roommate) *",
      age: "Age *",
      idType: "ID Card Type *",
      idNum: "ID Number *",
      idFile: "Upload ID (JPG / PDF, max 2 MB) *",
      types: [
        ["aadhaar", "Aadhaar Card"],
        ["voter_id", "Voter ID"],
        ["pan", "PAN Card"],
        ["driving_license", "Driving License"],
        ["passport", "Passport"],
        ["ration_card", "Ration Card"],
        ["birth_certificate", "Birth Certificate"],
        ["school_id", "School / College ID"],
        ["other", "Other Govt ID"]
      ]
    };

    while (container.children.length < count) {
      var card = createCoresidentCard(container.children.length, labels);
      container.appendChild(card);
      bindFileValidators(card);
      bindIntegerOnlyInputs(card);
    }
    while (container.children.length > count) {
      container.removeChild(container.lastElementChild);
    }
    if (inputEl.form) {
      updateFormSubmitState(inputEl.form);
    }
  }

  function bindIntegerOnlyInputs(root) {
    (root || document)
      .querySelectorAll('input[type="number"], input[type="tel"], input[inputmode="numeric"]')
      .forEach(function (inp) {
        if (inp.dataset.boundInt) return;
        inp.dataset.boundInt = "1";
        inp.addEventListener("keydown", function (e) {
          if (inp.getAttribute("inputmode") !== "numeric" && inp.type !== "number" && inp.type !== "tel") return;
          if (e.key === "." || e.key === "," || e.key === "e" || e.key === "E" || e.key === "+" || e.key === "-") {
            e.preventDefault();
          }
        });
        inp.addEventListener("input", function () {
          if (inp.getAttribute("inputmode") !== "numeric" && inp.type !== "number" && inp.type !== "tel") return;
          var cleaned = inp.value.replace(/\D/g, "");
          if (inp.value !== cleaned) {
            inp.value = cleaned;
          }
        });
      });
  }
  bindIntegerOnlyInputs(document);

  document.querySelectorAll("input[data-coresident-target]").forEach(function (inp) {
    renderCoresidentSlots(inp);
    inp.addEventListener("input", function () { renderCoresidentSlots(inp); });
    inp.addEventListener("change", function () { renderCoresidentSlots(inp); });
    inp.addEventListener("keyup", function () { renderCoresidentSlots(inp); });
  });

  // 4. Zero-Reload Live Search on Owner & Admin Pages
  document.querySelectorAll("form[data-no-reload-search]").forEach(function (f) {
    f.addEventListener("submit", function (e) { e.preventDefault(); });
  });

  var ownerSearchInp = document.querySelector("[data-owner-search]");
  var ownerFilterSel = document.querySelector("[data-owner-filter]");
  if (ownerSearchInp || ownerFilterSel) {
    var ownerCards = Array.from(document.querySelectorAll("[data-owner-tenant-card]"));
    var noMatchBox = document.getElementById("owner-no-match");
    var countEl = document.getElementById("owner-match-count");

    var applyOwnerFilter = function () {
      var q = ownerSearchInp ? ownerSearchInp.value.trim().toLowerCase() : "";
      var f = ownerFilterSel ? ownerFilterSel.value : "all";
      var shown = 0;

      ownerCards.forEach(function (card) {
        var hay = card.getAttribute("data-search") || "";
        var okSearch = !q || hay.indexOf(q) !== -1;
        var okFilter = true;
        var ms = card.getAttribute("data-month-status") || "";
        if (f === "pending") okFilter = card.getAttribute("data-approval") === "pending";
        else if (f === "owner_filled") okFilter = card.getAttribute("data-owner-filled") === "1";
        else if (f === "unpaid") okFilter = (ms === "unpaid" || ms === "partial");
        else if (f === "rent_not_set") okFilter = ms === "rent_not_set";
        else if (f === "paid") okFilter = (ms === "paid" || ms === "advance");
        else if (f === "overdue") okFilter = card.getAttribute("data-overdue") === "1";
        else if (f === "pending_payment") okFilter = Number(card.getAttribute("data-pending-amt") || "0") > 0;

        var vis = okSearch && okFilter;
        card.style.display = vis ? "" : "none";
        if (vis) shown += 1;
      });

      if (noMatchBox) noMatchBox.style.display = shown === 0 ? "" : "none";
      if (countEl) {
        var lang = document.documentElement.lang === "hi" ? "hi" : "en";
        countEl.textContent = lang === "hi"
          ? ("दिख रहे हैं: " + shown + " / " + ownerCards.length)
          : ("Showing " + shown + " of " + ownerCards.length);
      }
    };

    if (ownerSearchInp) ownerSearchInp.addEventListener("input", applyOwnerFilter);
    if (ownerFilterSel) ownerFilterSel.addEventListener("change", applyOwnerFilter);
    applyOwnerFilter();
  }

  var adminSearchInp = document.querySelector("[data-admin-search-input]");
  if (adminSearchInp) {
    var ownerBlocks = Array.from(document.querySelectorAll("[data-admin-owner-block]"));
    var adminStatusEl = document.getElementById("admin-search-status");

    var applyAdminSearch = function () {
      var q = adminSearchInp.value.trim().toLowerCase();
      var visibleOwners = 0;

      ownerBlocks.forEach(function (block) {
        var ownerBlob = block.getAttribute("data-search") || "";
        var tenantRows = Array.from(block.querySelectorAll("[data-admin-tenant-row]"));
        var paymentRows = Array.from(block.querySelectorAll("[data-admin-payment-row]"));

        if (!q) {
          block.style.display = "";
          tenantRows.forEach(function (tr) { tr.style.display = ""; });
          paymentRows.forEach(function (pr) { pr.style.display = ""; });
          visibleOwners += 1;
          return;
        }

        var ownerSelfMatch = ownerBlob.indexOf(q) !== -1;
        var matchedTenants = 0;
        tenantRows.forEach(function (tr) {
          var tBlob = tr.getAttribute("data-search") || "";
          var match = ownerSelfMatch || tBlob.indexOf(q) !== -1;
          tr.style.display = match ? "" : "none";
          if (match) {
            matchedTenants += 1;
            if (tBlob.indexOf(q) !== -1) tr.open = true;
          }
        });

        var matchedPayments = 0;
        paymentRows.forEach(function (pr) {
          var pBlob = pr.getAttribute("data-search") || "";
          var match = ownerSelfMatch || pBlob.indexOf(q) !== -1;
          pr.style.display = match ? "" : "none";
          if (match) matchedPayments += 1;
        });

        var showBlock = ownerSelfMatch || matchedTenants > 0 || matchedPayments > 0;
        block.style.display = showBlock ? "" : "none";
        if (showBlock) {
          block.open = true;
          visibleOwners += 1;
        }
      });

      if (adminStatusEl) {
        var lang = document.documentElement.lang === "hi" ? "hi" : "en";
        adminStatusEl.textContent = q
          ? (lang === "hi" ? ("मिलान वाले मालिक: " + visibleOwners) : ("Matching owners: " + visibleOwners))
          : "";
      }
    };

    adminSearchInp.addEventListener("input", applyAdminSearch);
  }

  // 5. Inline JPG & PDF (<= 2 MB) Validation, Mandatory Column Highlight & Scroll, + Compression
  function getLang() {
    return document.documentElement.lang === "hi" ? "hi" : "en";
  }

  function isAllowedFile(file) {
    var name = (file.name || "").toLowerCase();
    var type = (file.type || "").toLowerCase();
    var okExt = name.endsWith(".jpg") || name.endsWith(".jpeg") || name.endsWith(".pdf");
    var okType = type === "image/jpeg" || type === "image/jpg" || type === "application/pdf" || type === "";
    return okExt && okType;
  }

  function isJpgFile(file) {
    if (!file) return false;
    var name = (file.name || "").toLowerCase();
    var type = (file.type || "").toLowerCase();
    return name.endsWith(".jpg") || name.endsWith(".jpeg") || type === "image/jpeg" || type === "image/jpg";
  }

  var MAX_RAW_JPG_BYTES = 15 * 1024 * 1024;

  function setFileMessage(inp, text, isError) {
    var grp = inp.closest(".form-group") || inp.parentNode;
    if (!grp) return;
    var el = grp.querySelector('[data-file-msg="1"]');
    if (!text) {
      if (el) el.remove();
      inp.dataset.fileError = "";
      return;
    }
    if (!el) {
      el = document.createElement("div");
      el.setAttribute("data-file-msg", "1");
      if (inp.nextSibling) grp.insertBefore(el, inp.nextSibling);
      else grp.appendChild(el);
    }
    el.className = isError ? "file-error-msg" : "file-ok-msg";
    el.textContent = text;
    inp.dataset.fileError = isError ? "1" : "";
  }

  function validateFileInput(inp) {
    if (!inp.files || !inp.files[0]) {
      inp.dataset.fileBusy = "";
      setFileMessage(inp, "", false);
      if (inp.form) updateFormSubmitState(inp.form);
      return true;
    }
    var f = inp.files[0];
    var lang = getLang();
    if (!isAllowedFile(f)) {
      inp.dataset.fileBusy = "";
      inp.value = "";
      setFileMessage(
        inp,
        lang === "hi" ? "केवल JPG या PDF फ़ाइल ही अपलोड करें।" : "Only JPG and PDF files are supported.",
        true
      );
      setFieldMissingState(inp, true, "");
      if (inp.form) updateFormSubmitState(inp.form);
      return false;
    }
    if (f.size > MAX_BYTES) {
      if (isJpgFile(f) && f.size <= MAX_RAW_JPG_BYTES && typeof DataTransfer !== "undefined") {
        inp.dataset.fileBusy = "1";
        setFileMessage(
          inp,
          lang === "hi" ? "फ़ोटो का आकार 2 MB से कम किया जा रहा है..." : "Compressing photo to fit under 2 MB...",
          false
        );
        setFieldMissingState(inp, false);
        if (inp.form) updateFormSubmitState(inp.form);
        compressJpegToLimit(f, MAX_BYTES).then(function (compressed) {
          inp.dataset.fileBusy = "";
          if (compressed && compressed.size <= MAX_BYTES) {
            try {
              var dt = new DataTransfer();
              dt.items.add(compressed);
              inp.files = dt.files;
              var kb = Math.max(1, Math.round(compressed.size / 1024));
              setFileMessage(inp, "✓ " + compressed.name + " (" + kb + " KB)", false);
              setFieldMissingState(inp, false);
              if (inp.form) updateFormSubmitState(inp.form);
              return;
            } catch (_e) {}
          }
          var mb = (f.size / (1024 * 1024)).toFixed(2);
          inp.value = "";
          setFileMessage(
            inp,
            lang === "hi"
              ? "फ़ाइल का आकार 2 MB से अधिक है (" + mb + " MB)। कृपया 2 MB से छोटी फ़ाइल चुनें।"
              : "File size exceeds 2 MB limit (" + mb + " MB). Please choose a smaller file.",
            true
          );
          setFieldMissingState(inp, true, "");
          if (inp.form) updateFormSubmitState(inp.form);
        });
        return true;
      }
      var mb = (f.size / (1024 * 1024)).toFixed(2);
      inp.dataset.fileBusy = "";
      inp.value = "";
      setFileMessage(
        inp,
        lang === "hi"
          ? "फ़ाइल का आकार 2 MB से अधिक है (" + mb + " MB)। कृपया 2 MB से छोटी फ़ाइल चुनें।"
          : "File size exceeds 2 MB limit (" + mb + " MB). Please choose a smaller file.",
        true
      );
      setFieldMissingState(inp, true, "");
      if (inp.form) updateFormSubmitState(inp.form);
      return false;
    }
    inp.dataset.fileBusy = "";
    var kb = Math.max(1, Math.round(f.size / 1024));
    setFileMessage(inp, "✓ " + f.name + " (" + kb + " KB)", false);
    setFieldMissingState(inp, false);
    if (inp.form) updateFormSubmitState(inp.form);
    return true;
  }

  function bindFileValidators(root) {
    (root || document).querySelectorAll('input[type="file"]').forEach(function (inp) {
      if (inp.dataset.boundValidate) return;
      inp.dataset.boundValidate = "1";
      inp.addEventListener("change", function () { validateFileInput(inp); });
    });
  }
  bindFileValidators(document);

  function isControlVisible(el) {
    if (!el || el.disabled || el.type === "hidden") return false;
    if (el.closest('[style*="display: none"], [style*="display:none"], [hidden], .wizard-step-hidden')) return false;
    if (el.closest("details") && !el.closest("details").open) return false;
    return true;
  }

  function isFieldComplete(el) {
    if (!el || el.disabled) return true;
    if (el.type === "file") {
      if (el.dataset.fileBusy === "1" || el.dataset.fileError === "1") return false;
      if (!el.required) return true;
      return !!(el.files && el.files.length > 0 && isAllowedFile(el.files[0]) && el.files[0].size <= MAX_BYTES);
    }
    var val = (el.value || "").trim();
    if (el.required) {
      return val !== "" && el.checkValidity();
    }
    if (val !== "" && !el.checkValidity()) {
      return false;
    }
    return true;
  }

  function getMissingMessage(el) {
    var lang = getLang();
    if (el.type === "file") {
      return lang === "hi"
        ? "यह अनिवार्य दस्तावेज़ (JPG/PDF, अधिकतम 2 MB) अपलोड करें।"
        : "Please upload this mandatory document (JPG/PDF, max 2 MB).";
    }
    var val = (el.value || "").trim();
    if (val !== "" && !el.checkValidity()) {
      return lang === "hi"
        ? "कृपया इस कॉलम में सही और पूरा विवरण भरें।"
        : "Please enter complete valid details in this mandatory column.";
    }
    return lang === "hi"
      ? "यह अनिवार्य कॉलम भरा नहीं गया है — कृपया इसे भरें।"
      : "This mandatory column is not filled — please fill it.";
  }

  function setFieldMissingState(el, isMissing, customMsg) {
    var grp = el.closest(".form-group");
    if (!grp) return;
    var hint = grp.querySelector('[data-missing-hint="1"]');
    var hasFileErr = !!grp.querySelector(".file-error-msg");
    if (isMissing) {
      grp.classList.add("field-missing");
      var cardEl = grp.closest(".tenant-item");
      if (cardEl) cardEl.classList.add("card-missing");
      if (customMsg && !hasFileErr) {
        if (!hint) {
          hint = document.createElement("div");
          hint.className = "field-missing-hint";
          hint.setAttribute("data-missing-hint", "1");
          grp.appendChild(hint);
        }
        hint.textContent = customMsg;
      } else if (hint && !customMsg) {
        hint.remove();
      }
    } else {
      if (!hasFileErr) grp.classList.remove("field-missing");
      if (hint) hint.remove();
      var parentCard = grp.closest(".tenant-item");
      if (parentCard && !parentCard.querySelector(".form-group.field-missing")) {
        parentCard.classList.remove("card-missing");
      }
    }
  }

  function getMissingFields(form) {
    var controls = Array.from(form.querySelectorAll("input, select, textarea"));
    return controls.filter(function (el) {
      return isControlVisible(el) && !isFieldComplete(el);
    });
  }

  function updateFormSubmitState(form) {
    if (!form || form.dataset.ksValidate !== "1") return;
    var btns = Array.from(form.querySelectorAll('button[type="submit"]'));
    if (!btns.length) return;
    var missing = getMissingFields(form);
    var lang = getLang();
    var incomplete = missing.length > 0;
    btns.forEach(function (btn) {
      if (incomplete) {
        btn.classList.add("btn-incomplete");
        btn.setAttribute("aria-disabled", "true");
        btn.title = lang === "hi"
          ? "कृपया पहले सभी अनिवार्य (*) कॉलम भरें"
          : "Please fill all mandatory (*) fields first";
      } else {
        btn.classList.remove("btn-incomplete");
        btn.removeAttribute("aria-disabled");
        btn.removeAttribute("title");
      }
    });
  }

  function focusAndScrollMissing(missing) {
    if (!missing || !missing.length) return;
    var first = missing[0];
    var det = first.closest("details");
    if (det) det.open = true;
    var target = first.closest(".form-group") || first;
    target.scrollIntoView({ behavior: "smooth", block: "center" });
    setTimeout(function () {
      try { first.focus({ preventScroll: true }); } catch (_e) {}
    }, 180);
  }

  document.querySelectorAll("form").forEach(function (form) {
    if (form.getAttribute("data-no-reload-search") === "1") return;
    if ((form.getAttribute("method") || "get").toLowerCase() !== "post") return;
    var hasRequired = !!form.querySelector("[required], [data-coresident-target], [data-txn-target]");
    if (!hasRequired) return;

    form.dataset.ksValidate = "1";
    form.setAttribute("novalidate", "novalidate");
    updateFormSubmitState(form);

    form.addEventListener("input", function (e) {
      var target = e.target;
      if (target && isFieldComplete(target)) setFieldMissingState(target, false);
      updateFormSubmitState(form);
    });

    form.addEventListener("change", function (e) {
      var target = e.target;
      if (target && target.type !== "file" && isFieldComplete(target)) setFieldMissingState(target, false);
      updateFormSubmitState(form);
    });

    form.addEventListener("submit", function (e) {
      if (form.dataset.compressedDone === "1") return;
      Array.from(form.querySelectorAll("input, select, textarea")).forEach(function (el) {
        if (el.type === "file") return;
        if (!isControlVisible(el) || isFieldComplete(el)) {
          setFieldMissingState(el, false);
        }
      });
      var missing = getMissingFields(form);
      if (missing.length > 0) {
        e.preventDefault();
        e.stopImmediatePropagation();
        missing.forEach(function (el) {
          setFieldMissingState(el, true, getMissingMessage(el));
        });
        focusAndScrollMissing(missing);
        updateFormSubmitState(form);
      }
    });
  });

  function compressJpegPass(file, maxDim, quality) {
    return new Promise(function (resolve) {
      if (!file || !isJpgFile(file)) {
        resolve(file);
        return;
      }
      var reader = new FileReader();
      reader.onload = function (ev) {
        var img = new Image();
        img.onload = function () {
          var w = img.width;
          var h = img.height;
          if (w > maxDim || h > maxDim) {
            if (w >= h) { h = Math.round((h * maxDim) / w); w = maxDim; }
            else { w = Math.round((w * maxDim) / h); h = maxDim; }
          }
          var canvas = document.createElement("canvas");
          canvas.width = w;
          canvas.height = h;
          canvas.getContext("2d").drawImage(img, 0, 0, w, h);
          canvas.toBlob(function (blob) {
            if (!blob || blob.size >= file.size) { resolve(file); return; }
            var base = (file.name || "doc").replace(/\.[^.]+$/, "");
            resolve(new File([blob], base + ".jpg", { type: "image/jpeg" }));
          }, "image/jpeg", quality);
        };
        img.onerror = function () { resolve(file); };
        img.src = ev.target.result;
      };
      reader.onerror = function () { resolve(file); };
      reader.readAsDataURL(file);
    });
  }

  async function compressJpegToLimit(file, maxBytes) {
    if (!file || !isJpgFile(file)) return file;
    var attempts = [[1280, 0.78], [1024, 0.68], [900, 0.54]];
    var best = file;
    for (var i = 0; i < attempts.length; i++) {
      var candidate = await compressJpegPass(file, attempts[i][0], attempts[i][1]);
      if (candidate && candidate.size < best.size) best = candidate;
      if (best.size <= maxBytes) break;
    }
    return best;
  }

  function compressJpegFile(file) {
    if (!file || !isJpgFile(file) || file.size < 300 * 1024) {
      return Promise.resolve(file);
    }
    return compressJpegPass(file, 1280, 0.78);
  }

  document.querySelectorAll("form[data-compress-uploads]").forEach(function (form) {
    form.addEventListener("submit", async function (e) {
      if (form.dataset.compressedDone === "1") return;
      var inputs = Array.from(form.querySelectorAll('input[type="file"]:not(:disabled)'));
      for (var j = 0; j < inputs.length; j++) {
        if (!validateFileInput(inputs[j])) { e.preventDefault(); return; }
      }
      var hasJpg = inputs.some(function (inp) {
        return inp.files && inp.files[0] && (inp.files[0].type || "").toLowerCase() === "image/jpeg";
      });
      if (!hasJpg || typeof DataTransfer === "undefined") return;

      e.preventDefault();
      var submitBtn = form.querySelector('button[type="submit"]');
      if (submitBtn) submitBtn.disabled = true;

      try {
        for (var i = 0; i < inputs.length; i++) {
          var inp = inputs[i];
          if (inp.files && inp.files[0] && (inp.files[0].type || "").toLowerCase() === "image/jpeg") {
            var compressed = await compressJpegFile(inp.files[0]);
            var dt = new DataTransfer();
            dt.items.add(compressed);
            inp.files = dt.files;
          }
        }
      } catch (_err) {
        // Fall back to original files if DataTransfer/compression fails on an older browser
      }
      form.dataset.compressedDone = "1";
      form.submit();
    });
  });

  // 6. Optimistic UI updates with background sync on Admin / action forms
  function showBgToast(text, isError) {
    var toast = document.getElementById("ks-bg-toast");
    if (!toast) {
      toast = document.createElement("div");
      toast.id = "ks-bg-toast";
      toast.style.cssText = "position:fixed;bottom:76px;right:16px;z-index:1200;padding:10px 14px;border-radius:10px;font-weight:700;font-size:13px;color:#fff;box-shadow:0 4px 14px rgba(0,0,0,0.2);transition:opacity 0.2s;";
      document.body.appendChild(toast);
    }
    toast.textContent = text;
    toast.style.background = isError ? "#c5221f" : "#0b2545";
    toast.style.opacity = "1";
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { toast.style.opacity = "0"; }, 2800);
  }

  document.querySelectorAll("form[data-optimistic-remove]").forEach(function (form) {
    form.addEventListener("submit", function (e) {
      var targetId = form.getAttribute("data-optimistic-remove");
      var modal = document.getElementById("admin-delete-modal");
      if (modal) modal.style.display = "none";
      if (!targetId) return;
      e.preventDefault();
      var targets = Array.from(document.querySelectorAll('[data-optimistic-id="' + targetId + '"]'));
      var lang = document.documentElement.lang === "hi" ? "hi" : "en";
      var buttons = Array.from(form.querySelectorAll('button[type="submit"], button:not([type])'));
      buttons.forEach(function (b) { b.disabled = true; });
      showBgToast(lang === "hi" ? "सर्वर पर सहेजा जा रहा है..." : "Saving...", false);

      var fd;
      try {
        fd = e.submitter ? new FormData(form, e.submitter) : new FormData(form);
      } catch (_err) {
        fd = new FormData(form);
      }
      if (e.submitter && e.submitter.name && !fd.has(e.submitter.name)) {
        fd.append(e.submitter.name, e.submitter.value || "");
      }

      fetch(form.action, {
        method: "POST",
        body: fd,
        headers: { "X-Requested-With": "fetch" },
        credentials: "same-origin",
      }).then(async function (res) {
        var ct = (res.headers.get("content-type") || "").toLowerCase();
        var data = ct.indexOf("application/json") !== -1 ? await res.json().catch(function () { return null; }) : null;
        if (!res.ok || (data && data.ok === false)) {
          throw new Error((data && (data.error || data.message)) || "Request failed");
        }
        targets.forEach(function (el) { el.style.display = "none"; });
        showBgToast((data && data.message) || (lang === "hi" ? "सहेजा गया!" : "Saved!"), false);
      }).catch(function (err) {
        buttons.forEach(function (b) { b.disabled = false; });
        var fallback = lang === "hi" ? "अनुरोध विफल रहा। कृपया पुनः प्रयास करें।" : "Action failed. Please retry.";
        showBgToast((err && err.message && err.message !== "Request failed") ? err.message : fallback, true);
      });
    });
  });

  // 10. Brute-force Login Lockout Live Countdown & Submit Lock
  var lockBox = document.getElementById("login-lockout-box");
  if (lockBox) {
    var msgEl = lockBox.querySelector("[data-lockout-msg]");
    var btnId = lockBox.getAttribute("data-submit-btn");
    var submitBtn = btnId ? document.getElementById(btnId) : null;
    var reqAdmin = lockBox.getAttribute("data-requires-admin") === "1";
    var secLeft = parseInt(lockBox.getAttribute("data-lockout-sec") || "0", 10);
    var prefix = lockBox.getAttribute("data-prefix") || "Wait time: ";
    var unlockedText = lockBox.getAttribute("data-unlocked-text") || "Timer finished! You may try logging in again.";
    var adminText = lockBox.getAttribute("data-admin-text") || "Locked — Only Admin can remove this lock.";

    function fmtLockTime(total) {
      var h = Math.floor(total / 3600);
      var m = Math.floor((total % 3600) / 60);
      var s = total % 60;
      if (h > 0) return pad(h) + "h " + pad(m) + "m " + pad(s) + "s";
      if (m > 0) return pad(m) + "m " + pad(s) + "s";
      return pad(s) + "s";
    }

    function renderLockout() {
      if (reqAdmin) {
        if (submitBtn) submitBtn.disabled = true;
        if (msgEl) {
          msgEl.textContent = secLeft > 0 ? adminText + " (" + fmtLockTime(secLeft) + ")" : adminText;
        }
        return;
      }
      if (secLeft > 0) {
        if (submitBtn) submitBtn.disabled = true;
        if (msgEl) msgEl.textContent = prefix + fmtLockTime(secLeft);
      } else {
        if (submitBtn) submitBtn.disabled = false;
        lockBox.className = "alert alert-info";
        if (msgEl) msgEl.textContent = unlockedText;
      }
    }

    renderLockout();
    if (secLeft > 0) {
      var lockTimer = setInterval(function () {
        secLeft -= 1;
        renderLockout();
        if (secLeft <= 0) {
          clearInterval(lockTimer);
        }
      }, 1000);
    }
  }

  // 11. Complete Google Role Switcher (Tenant vs Property Owner)
  var gRoleSel = document.getElementById("google_role_choice");
  if (gRoleSel) {
    var gTenantBox = document.getElementById("google-tenant-fields");
    var gOwnerBox = document.getElementById("google-owner-fields");
    var gPropName = document.getElementById("g_prop_name");
    var syncGoogleRole = function () {
      var isOwner = gRoleSel.value === "owner";
      if (gTenantBox) gTenantBox.style.display = isOwner ? "none" : "block";
      if (gOwnerBox) gOwnerBox.style.display = isOwner ? "block" : "none";
      if (gPropName) gPropName.required = isOwner;
    };
    syncGoogleRole();
    gRoleSel.addEventListener("change", syncGoogleRole);
  }

  // 12. R04 Approved ID Type Toggle (Aadhaar 12 digits vs Other ID >= 4 chars)
  document.querySelectorAll("select[data-primary-id-select]").forEach(function (sel) {
    var targetId = sel.getAttribute("data-primary-id-select");
    var inp = targetId ? document.getElementById(targetId) : null;
    if (!inp) return;
    function syncPrimaryIdInput() {
      if (sel.value === "aadhaar") {
        inp.setAttribute("inputmode", "numeric");
        inp.setAttribute("pattern", "[0-9]{12}");
        inp.setAttribute("maxlength", "12");
        inp.removeAttribute("minlength");
        inp.value = inp.value.replace(/\D/g, "").slice(0, 12);
      } else {
        inp.setAttribute("inputmode", "text");
        inp.removeAttribute("pattern");
        inp.removeAttribute("maxlength");
        inp.setAttribute("minlength", "4");
      }
      if (inp.form) updateFormSubmitState(inp.form);
    }
    inp.addEventListener("input", function () {
      if (sel.value === "aadhaar") {
        var digits = inp.value.replace(/\D/g, "").slice(0, 12);
        if (inp.value !== digits) inp.value = digits;
      }
    });
    syncPrimaryIdInput();
    sel.addEventListener("change", syncPrimaryIdInput);
  });

  // 13. J01 / D10 Explicit Reveal Full ID Numbers on Authorized Detail Views
  document.querySelectorAll("button[data-reveal-ids-btn]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var key = btn.getAttribute("data-reveal-ids-btn");
      var url = btn.getAttribute("data-reveal-url");
      var out = document.querySelector('[data-reveal-output="' + key + '"]');
      if (!url || !out) return;
      btn.disabled = true;
      fetch(url, {
        method: "POST",
        headers: { "X-Requested-With": "fetch" },
        credentials: "same-origin",
      }).then(async function (res) {
        var data = await res.json().catch(function () { return null; });
        if (!res.ok || !data || data.ok === false) {
          throw new Error((data && data.error) || "Unable to reveal IDs");
        }
        var lines = [];
        lines.push((data.primary_id_type || "ID").toUpperCase() + ": " + (data.primary_id_number || data.aadhaar_number || "-"));
        if (data.secondary_id_number) {
          lines.push((data.secondary_id_type || "Secondary ID") + ": " + data.secondary_id_number);
        }
        if (Array.isArray(data.members) && data.members.length > 0) {
          data.members.forEach(function (m) {
            lines.push((m.full_name || "Member") + " (" + (m.id_type || "ID") + "): " + (m.id_number || "-"));
          });
        }
        out.textContent = lines.join(" | ");
        out.style.display = "block";
      }).catch(function (err) {
        btn.disabled = false;
        showBgToast((err && err.message) || "Unable to reveal IDs", true);
      });
    });
  });

  // 14. Phase 4 Step 1: Accessible Password Show/Hide Toggle
  document.querySelectorAll("button[data-pwd-toggle]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var targetId = btn.getAttribute("data-pwd-toggle");
      var inp = targetId ? document.getElementById(targetId) : null;
      if (!inp) return;
      var showing = inp.type === "text";
      inp.type = showing ? "password" : "text";
      var showLabel = btn.getAttribute("data-show-label") || "Show";
      var hideLabel = btn.getAttribute("data-hide-label") || "Hide";
      btn.textContent = showing ? showLabel : hideLabel;
      btn.setAttribute("aria-pressed", showing ? "false" : "true");
    });
  });

  // 15. Phase 4 Step 1: Onboarding "I live alone" vs "Others live with me" choice pills
  document.querySelectorAll("[data-living-choice]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var group = btn.closest("[data-living-group]");
      var inputId = group ? group.getAttribute("data-living-group") : "";
      var numInput = inputId ? document.getElementById(inputId) : null;
      if (!numInput) return;
      var mode = btn.getAttribute("data-living-choice");
      group.querySelectorAll("[data-living-choice]").forEach(function (other) {
        other.classList.toggle("active", other === btn);
        other.setAttribute("aria-pressed", other === btn ? "true" : "false");
      });
      if (mode === "alone") {
        numInput.value = "0";
      } else if ((parseInt(numInput.value || "0", 10) || 0) < 1) {
        numInput.value = "1";
      }
      numInput.dispatchEvent(new Event("input", { bubbles: true }));
      if (mode === "others") {
        numInput.focus();
      }
    });
  });

  // 16. Track A (C01): 5-Step Tenant Onboarding Wizard with Per-Step Validation & Review Summary
  document.querySelectorAll("form[data-onb-wizard]").forEach(function (form) {
    var steps = Array.from(form.querySelectorAll("[data-wizard-step]"));
    var stepBtns = Array.from(document.querySelectorAll("[data-wizard-goto]"));
    if (steps.length < 2) return;
    var currentStep = 1;

    function getStepControls(stepEl) {
      return Array.from(stepEl.querySelectorAll("input, select, textarea")).filter(function (el) {
        if (el.disabled || el.type === "hidden") return false;
        if (el.closest('[style*="display: none"], [style*="display:none"], [hidden]')) return false;
        if (el.closest("details") && !el.closest("details").open) return false;
        return true;
      });
    }

    function stepHasMissing(stepEl) {
      return getStepControls(stepEl).filter(function (el) { return !isFieldComplete(el); });
    }

    function populateReviewSummary() {
      var box = document.getElementById("onb-review-summary");
      if (!box) return;
      var lang = getLang();
      var getVal = function (id) {
        var el = document.getElementById(id);
        if (!el) return "-";
        if (el.tagName === "SELECT" && el.selectedIndex >= 0) return el.options[el.selectedIndex].text || el.value || "-";
        return (el.value || "").trim() || "-";
      };
      var idNum = getVal("primary_id_number");
      var masked = idNum.length > 4 ? ("••••" + idNum.slice(-4)) : idNum;
      var fileInp = document.getElementById("aadhaar_file");
      var fileLabel = (fileInp && fileInp.files && fileInp.files[0]) ? fileInp.files[0].name : "-";
      var rows = [
        [lang === "hi" ? "पूरा नाम" : "Full Name", getVal("full_name")],
        [lang === "hi" ? "कमरा / फ्लैट" : "Room / Flat", getVal("room_number")],
        [lang === "hi" ? "गृह नगर" : "Hometown", getVal("hometown")],
        [lang === "hi" ? "पहचान पत्र" : "Primary ID", getVal("primary_id_type") + " (" + masked + ")"],
        [lang === "hi" ? "पहचान फ़ाइल" : "ID File", fileLabel],
        [lang === "hi" ? "आपातकालीन संपर्क" : "Emergency Contact", getVal("emergency_contact_name") + " (" + getVal("emergency_contact_phone") + ")"],
        [lang === "hi" ? "साथ रहने वाले सदस्य" : "Additional People", getVal("tenant_num_people")],
      ];
      box.innerHTML = rows.map(function (r) {
        var rowDiv = document.createElement("div");
        rowDiv.className = "kv-row";
        var lSpan = document.createElement("span");
        lSpan.className = "kv-label";
        lSpan.textContent = r[0];
        var vSpan = document.createElement("span");
        vSpan.className = "kv-value";
        vSpan.textContent = r[1];
        rowDiv.appendChild(lSpan);
        rowDiv.appendChild(vSpan);
        return rowDiv.outerHTML;
      }).join("");
    }

    function showStep(n) {
      currentStep = Math.max(1, Math.min(steps.length, n));
      steps.forEach(function (st, idx) {
        var active = (idx + 1) === currentStep;
        st.classList.toggle("wizard-step-hidden", !active);
      });
      stepBtns.forEach(function (btn, idx) {
        var sn = idx + 1;
        btn.classList.toggle("active", sn === currentStep);
        btn.classList.toggle("done", sn < currentStep);
        btn.setAttribute("aria-current", sn === currentStep ? "step" : "false");
      });
      if (currentStep === steps.length) populateReviewSummary();
      updateFormSubmitState(form);
    }

    form.querySelectorAll("[data-wizard-next]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var stepEl = steps[currentStep - 1];
        var missing = stepHasMissing(stepEl);
        if (missing.length > 0) {
          missing.forEach(function (el) {
            setFieldMissingState(el, true, getMissingMessage(el));
          });
          focusAndScrollMissing(missing);
          return;
        }
        showStep(currentStep + 1);
        var hdr = document.getElementById("onboarding-heading");
        if (hdr) hdr.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });

    form.querySelectorAll("[data-wizard-prev]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        showStep(currentStep - 1);
      });
    });

    stepBtns.forEach(function (btn) {
      btn.addEventListener("click", function () {
        var target = parseInt(btn.getAttribute("data-wizard-goto") || "1", 10);
        if (target <= currentStep) {
          showStep(target);
          return;
        }
        for (var s = currentStep; s < target; s++) {
          var missing = stepHasMissing(steps[s - 1]);
          if (missing.length > 0) {
            showStep(s);
            missing.forEach(function (el) {
              setFieldMissingState(el, true, getMissingMessage(el));
            });
            focusAndScrollMissing(missing);
            return;
          }
        }
        showStep(target);
      });
    });

    form.addEventListener("submit", function (e) {
      if (form.dataset.compressedDone === "1") return;
      for (var s = 0; s < steps.length; s++) {
        var missing = stepHasMissing(steps[s]);
        if (missing.length > 0) {
          e.preventDefault();
          e.stopImmediatePropagation();
          showStep(s + 1);
          missing.forEach(function (el) {
            setFieldMissingState(el, true, getMissingMessage(el));
          });
          focusAndScrollMissing(missing);
          return;
        }
      }
    }, true);

    showStep(1);
  });
})();
