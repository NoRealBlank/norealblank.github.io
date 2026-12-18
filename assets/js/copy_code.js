// create element for copy button in code blocks
var codeBlocks = document.querySelectorAll("pre");
codeBlocks.forEach(function (codeBlock) {
  if (
    (codeBlock.querySelector("pre:not(.lineno)") || codeBlock.querySelector("code")) &&
    codeBlock.querySelector("code:not(.language-chartjs)") &&
    codeBlock.querySelector("code:not(.language-diff2html)") &&
    codeBlock.querySelector("code:not(.language-echarts)") &&
    codeBlock.querySelector("code:not(.language-geojson)") &&
    codeBlock.querySelector("code:not(.language-mermaid)") &&
    codeBlock.querySelector("code:not(.language-plotly)") &&
    codeBlock.querySelector("code:not(.language-vega_lite)")
  ) {
    // create copy button
    var copyButton = document.createElement("button");
    copyButton.className = "copy";
    copyButton.type = "button";
    copyButton.setAttribute("aria-label", "Copy code to clipboard");
    copyButton.innerHTML = '<i class="fa-solid fa-clipboard"></i>';

    // get code from code block and copy to clipboard
    const status = document.createElement("span");
    status.className = "sr-only";
    status.setAttribute("role", "status");
    let resetTimer;
    copyButton.addEventListener("click", async function () {
      const source = codeBlock.querySelector("pre:not(.lineno)") || codeBlock.querySelector("code");
      clearTimeout(resetTimer);
      status.textContent = "";
      try {
        await navigator.clipboard.writeText(source.innerText.trim());
        copyButton.innerHTML = '<i class="fa-solid fa-clipboard-check"></i>';
        status.textContent = "Copied.";
      } catch {
        const range = document.createRange();
        range.selectNodeContents(source);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        copyButton.textContent = "Copy manually";
        status.textContent = "Copy failed. Code selected for manual copying.";
      }
      resetTimer = setTimeout(() => {
        copyButton.innerHTML = '<i class="fa-solid fa-clipboard"></i>';
      }, 3000);
    });

    // create wrapper div
    var wrapper = document.createElement("div");
    wrapper.className = "code-display-wrapper";

    // add copy button and code block to wrapper div
    const parent = codeBlock.parentElement;
    parent.insertBefore(wrapper, codeBlock);
    wrapper.append(codeBlock);
    wrapper.append(copyButton, status);
  }
});
