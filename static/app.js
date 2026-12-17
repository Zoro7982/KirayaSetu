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

  // 1. Live 18-minute countdown timers
  function tickCountdowns() {
    var nodes = document.querySelectorAll("[data-countdown-sec]");
    nodes.forEach(function (el) {
      var sec = parseInt(el.getAttribute("data-countdown-sec"), 10);
      if (isNaN(sec) || sec <= 0) {
        el.textContent = el.getAttribute("data-locked-text") || "Locked";
        el.className = "badge badge-rejected";
        var targetId = el.getAttribute("data-edit-btn");
        if (targetId) {
          var btn = document.getElementById(targetId);
          if (btn) btn.style.display = "none";
        }
        return;
      }
      sec -= 1;
      el.setAttribute("data-countdown-sec", String(sec));
      var m = Math.floor(sec / 60);
      var s = sec % 60;
      var prefix = el.getAttribute("data-prefix") || "";
      el.textContent = prefix + pad(m) + "m " + pad(s) + "s";
    });
  }
  if (document.querySelector("[data-countdown-sec]")) {
    setInterval(tickCountdowns, 1000);
  }

  // 2. Payment Mode Toggle (Cash removes/hides Txn ID + Screenshot; non-cash requires both)
  function syncPaymentMode(selectEl) {
    var targetId = selectEl.getAttribute("data-txn-target");
    var box = document.getElementById(targetId);
    if (!box) return;
    var isCash = selectEl.value === "cash";
    var txnInput = box.querySelector("[data-txn-id]");
    var ssInput = box.querySelector("[data-txn-ss]");
    var requireSs = selectEl.getAttribute("data-require-ss") !== "0";

    if (isCash) {
      box.style.display = "none";
      if (txnInput) { txnInput.required = false; txnInput.disabled = true; }
      if (ssInput) { ssInput.required = false; ssInput.disabled = true; }
    } else {
      box.style.display = "block";
      if (txnInput) { txnInput.disabled = false; txnInput.required = true; }
      if (ssInput) { ssInput.disabled = false; ssInput.required = requireSs; }
    }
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

    div.innerHTML =
      '<div style="font-weight:800;margin-bottom:8px;color:#0b2545;">' + labels.heading + (index + 1) + '</div>' +
      '<div class="grid-3">' +
        '<div class="form-group"><label>' + labels.name + '</label>' +
          '<input name="member_full_name" type="text" required></div>' +
        '<div class="form-group"><label>' + labels.rel + '</label>' +
          '<input name="member_relation" type="text" required></div>' +
        '<div class="form-group"><label>' + labels.age + '</label>' +
          '<input name="member_age" type="number" inputmode="numeric" pattern="[0-9]*" step="1" min="0" max="120" required></div>' +
      '</div>' +
      '<div class="grid-3">' +
        '<div class="form-group"><label>' + labels.idType + '</label>' +
          '<select name="member_id_type" required>' + optionsHtml + '</select></div>' +
        '<div class="form-group"><label>' + labels.idNum + '</label>' +
          '<input name="member_id_number" type="text" required></div>' +
        '<div class="form-group"><label>' + labels.idFile + '</label>' +
          '<input name="member_id_file" type="file" accept=".jpg,.jpeg,.pdf,image/jpeg,application/pdf" required></div>' +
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
  }

  function bindIntegerOnlyInputs(root) {
    (root || document)
      .querySelectorAll('input[type="number"], input[type="tel"], input[inputmode="numeric"]')
      .forEach(function (inp) {
        if (inp.dataset.boundInt) return;
        inp.dataset.boundInt = "1";
        inp.addEventListener("keydown", function (e) {
          if (e.key === "." || e.key === "," || e.key === "e" || e.key === "E" || e.key === "+" || e.key === "-") {
            e.preventDefault();
          }
        });
        inp.addEventListener("input", function () {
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
        if (f === "pending") okFilter = card.getAttribute("data-approval") === "pending";
        else if (f === "owner_filled") okFilter = card.getAttribute("data-owner-filled") === "1";
        else if (f === "unpaid") okFilter = card.getAttribute("data-month-status") !== "paid";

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

  // 5. Strict JPG & PDF (<= 2 MB) Client Validation + Gentle JPEG Compression
  function isAllowedFile(file) {
    var name = (file.name || "").toLowerCase();
    var type = (file.type || "").toLowerCase();
    var okExt = name.endsWith(".jpg") || name.endsWith(".jpeg") || name.endsWith(".pdf");
    var okType = type === "image/jpeg" || type === "image/jpg" || type === "application/pdf" || type === "";
    return okExt && okType;
  }

  function validateFileInput(inp) {
    if (!inp.files || !inp.files[0]) return true;
    var f = inp.files[0];
    var lang = document.documentElement.lang === "hi" ? "hi" : "en";
    if (!isAllowedFile(f)) {
      alert(lang === "hi" ? "केवल JPG या PDF फ़ाइल ही अपलोड करें।" : "Only JPG and PDF files are supported.");
      inp.value = "";
      return false;
    }
    if (f.size > MAX_BYTES) {
      alert(lang === "hi" ? "फ़ाइल का आकार 2 MB से अधिक नहीं होना चाहिए।" : "File size must not exceed 2 MB.");
      inp.value = "";
      return false;
    }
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

  function compressJpegFile(file) {
    return new Promise(function (resolve) {
      if (!file || (file.type || "").toLowerCase() !== "image/jpeg" || file.size < 300 * 1024) {
        resolve(file);
        return;
      }
      var reader = new FileReader();
      reader.onload = function (ev) {
        var img = new Image();
        img.onload = function () {
          var maxDim = 1280;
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
          }, "image/jpeg", 0.78);
        };
        img.onerror = function () { resolve(file); };
        img.src = ev.target.result;
      };
      reader.onerror = function () { resolve(file); };
      reader.readAsDataURL(file);
    });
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
      targets.forEach(function (el) { el.style.display = "none"; });
      var lang = document.documentElement.lang === "hi" ? "hi" : "en";
      showBgToast(lang === "hi" ? "बदलाव सेव हो रहा है..." : "Updated! Syncing in background...", false);

      fetch(form.action, {
        method: "POST",
        body: new FormData(form),
        credentials: "same-origin",
      }).then(function (res) {
        if (!res.ok) throw new Error("Sync failed");
        showBgToast(lang === "hi" ? "सर्वर से सिंक पूरा हुआ!" : "Synced!", false);
      }).catch(function () {
        targets.forEach(function (el) { el.style.display = ""; });
        showBgToast(lang === "hi" ? "सिंक विफल रहा। कृपया पुनः प्रयास करें।" : "Sync failed. Please retry.", true);
      });
    });
  });
})();
