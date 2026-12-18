$(document).ready(function () {
  $(".publication-content .links").on("click", ".abstract, .award, .bibtex", function () {
    const entry = this.closest(".publication-content");
    const type = ["abstract", "award", "bibtex"].find((name) => this.classList.contains(name));
    entry.querySelectorAll(":scope > .hidden").forEach((panel) => {
      const open = panel.classList.contains(type) && !panel.classList.contains("open");
      panel.classList.toggle("open", open);
      if (panel.classList.contains("bibtex")) {
        panel.hidden = !open;
        entry.querySelector("button.bibtex").setAttribute("aria-expanded", String(open));
      }
    });
  });
  $("a").removeClass("waves-effect waves-light");

  // bootstrap-toc
  if ($("#toc-sidebar").length) {
    // remove related publications years from the TOC
    $(".publications h2").each(function () {
      $(this).attr("data-toc-skip", "");
    });
    var navSelector = "#toc-sidebar";
    var $myNav = $(navSelector);
    Toc.init($myNav);
    $("body").scrollspy({
      target: navSelector,
      offset: 100,
    });
  }

  // add css to jupyter notebooks
  const cssLink = document.createElement("link");
  cssLink.href = "../css/jupyter.css";
  cssLink.rel = "stylesheet";
  cssLink.type = "text/css";

  let jupyterTheme = determineComputedTheme();

  $(".jupyter-notebook-iframe-container iframe").each(function () {
    $(this).contents().find("head").append(cssLink);

    if (jupyterTheme == "dark") {
      $(this).bind("load", function () {
        $(this).contents().find("body").attr({
          "data-jp-theme-light": "false",
          "data-jp-theme-name": "JupyterLab Dark",
        });
      });
    }
  });

  // trigger popovers
  $('[data-toggle="popover"]').popover({
    trigger: "hover focus",
  });
});
