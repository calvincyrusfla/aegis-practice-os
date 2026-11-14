// Matter picker: a text input with a listbox of matching matters (ARIA combobox pattern).

import { get } from '../api.js';
import { debounce, h } from '../ui.js';

/** Search open matters you may use; resolves to the list from GET /api/time/matters. */
export async function searchMatters(q, limit = 20) {
  const query = new URLSearchParams({ q: String(q ?? ''), limit: String(limit) });
  const data = await get('/api/time/matters?' + query.toString());
  return data && Array.isArray(data.matters) ? data.matters : [];
}

export function matterLabel(matter) {
  if (!matter) return '';
  return [matter.matter_number, matter.title].filter(Boolean).join(' ');
}

let pickerCount = 0;

/**
 * Returns a wrapper element holding the input and its listbox. The wrapper has .input (the text box),
 * .value (the chosen matter or null) and .setMatter(matter).
 */
export function createMatterPicker({ onSelect = () => {}, initialMatter = null, placeholder = 'Find a matter' } = {}) {
  pickerCount += 1;
  const listId = 'matter-picker-list-' + pickerCount;
  const input = h('input', {
    type: 'text',
    class: 'input matter-picker__input',
    role: 'combobox',
    'aria-autocomplete': 'list',
    'aria-expanded': 'false',
    'aria-controls': listId,
    'aria-label': 'Matter',
    autocomplete: 'off',
    placeholder,
  });
  const list = h('ul', { class: 'matter-picker__list', id: listId, role: 'listbox', hidden: true });
  const wrapper = h('div', { class: 'matter-picker' }, input, list);

  let results = [];
  let active = -1;
  let selected = initialMatter;
  let requestNo = 0;
  input.value = matterLabel(initialMatter);

  const close = () => {
    list.hidden = true;
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
    active = -1;
  };

  const highlight = (index) => {
    active = index;
    const options = list.querySelectorAll('[role="option"]');
    options.forEach((option, i) => option.setAttribute('aria-selected', String(i === index)));
    if (index >= 0 && options[index]) {
      input.setAttribute('aria-activedescendant', options[index].id);
      if (typeof options[index].scrollIntoView === 'function') options[index].scrollIntoView({ block: 'nearest' });
    } else {
      input.removeAttribute('aria-activedescendant');
    }
  };

  const choose = (matter) => {
    selected = matter;
    input.value = matterLabel(matter);
    close();
    onSelect(matter);
  };

  const show = (matters) => {
    results = matters;
    list.replaceChildren();
    if (matters.length === 0) {
      list.append(h('li', { class: 'matter-picker__empty', role: 'presentation' }, 'No matching open matters'));
    }
    matters.forEach((matter, i) => {
      const option = h(
        'li',
        {
          id: listId + '-' + i,
          role: 'option',
          class: 'matter-picker__option',
          'aria-selected': 'false',
          onmousedown: (event) => {
            event.preventDefault();
            choose(matter);
          },
        },
        h('span', { class: 'matter-picker__number mono tabular' }, matter.matter_number),
        h('span', { class: 'matter-picker__title' }, matter.title),
        h('span', { class: 'matter-picker__client muted' }, matter.client_name),
        matter.is_my_team ? h('span', { class: 'pill pill--gold matter-picker__mine' }, 'My matter') : null,
      );
      list.append(option);
    });
    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
    highlight(matters.length > 0 ? 0 : -1);
  };

  const search = debounce(async () => {
    const mine = (requestNo += 1);
    try {
      const matters = await searchMatters(input.value.trim());
      if (mine === requestNo && document.activeElement === input) show(matters);
    } catch (error) {
      if (mine !== requestNo) return;
      list.replaceChildren(h('li', { class: 'matter-picker__empty error', role: 'presentation' }, error.message));
      list.hidden = false;
      input.setAttribute('aria-expanded', 'true');
    }
  }, 200);

  input.addEventListener('input', search);
  input.addEventListener('focus', search);
  input.addEventListener('blur', () => {
    close();
    if (selected) input.value = matterLabel(selected);
  });
  input.addEventListener('keydown', (event) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      if (list.hidden) search();
      else if (results.length) highlight((active + 1) % results.length);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      if (results.length && !list.hidden) highlight((active - 1 + results.length) % results.length);
    } else if (event.key === 'Enter') {
      if (!list.hidden && active >= 0 && results[active]) {
        event.preventDefault();
        choose(results[active]);
      }
    } else if (event.key === 'Escape') {
      if (!list.hidden) {
        event.preventDefault();
        event.stopPropagation();
        close();
      }
    }
  });

  wrapper.input = input;
  Object.defineProperty(wrapper, 'value', { get: () => selected });
  wrapper.setMatter = (matter) => {
    selected = matter;
    input.value = matterLabel(matter);
  };
  return wrapper;
}
