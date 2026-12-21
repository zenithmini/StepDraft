// An ephemeral local tab capability. No PDM password or remote bearer reaches JS.
(() => {
  const key = 'stepdraft.tab';
  const token = new URLSearchParams(location.hash.slice(1)).get('pdm');
  if(token) history.replaceState(null,'',location.pathname);
  window.pdmSession=token||'';
  try {
    if(token) sessionStorage.setItem(key,token);
    else window.pdmSession=sessionStorage.getItem(key)||'';
  } catch(e) { /* Without tab storage, reopen the launch URL on refresh. */ }
})();
