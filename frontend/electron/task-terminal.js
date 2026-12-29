/* global document, connectTaskTerminal, Terminal */
let terminal;
connectTaskTerminal(input => {
  const container = document.querySelector("#terminal");
  container.hidden = false;
  terminal = new Terminal({
    cols: 80, rows: 18, fontSize: 14, theme: { background: "#101827" },
  });
  terminal.open(container);
  terminal.onData(input);
  terminal.focus();
}, data => terminal.write(data));
