/* Sikora and Humex side by side: both are always visible, the current one is lit. */
class WorkspaceSwitch extends HTMLElement {
  connectedCallback() {
    const coding = this.getAttribute('current') === 'code';
    const logo = this.querySelector('img') || Object.assign(document.createElement('img'), { src: 'logo.png' });
    logo.alt = 'Sikora AI'; logo.className = 'ws-logo';
    const nav = document.createElement('nav');
    nav.setAttribute('aria-label', 'Choose workspace');
    const choices = [
      ['tutor', 'Sikora AI', 'Learn, practise and explore', 'index.html'],
      ['code', 'Humex', 'Talk with Humo, your 3D companion', 'code.html']
    ];
    for (const [id, title, description, href] of choices) {
      const link = document.createElement('a');
      link.href = href; link.dataset.world = id; link.title = description;
      if (id === 'tutor') link.append(logo); else link.innerHTML = '<span class="ws-orb" aria-hidden="true"></span><strong>Humex</strong>';
      if (id === (coding ? 'code' : 'tutor')) link.setAttribute('aria-current', 'page');
      nav.append(link);
    }
    this.replaceChildren(nav);
  }
}
customElements.define('workspace-switch', WorkspaceSwitch);
