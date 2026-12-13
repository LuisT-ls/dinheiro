const brl = new Intl.NumberFormat('pt-BR', { style: 'currency', currency: 'BRL' });

interface CurrencyOptions {
  value: number | null | undefined;
  change: (value: number | undefined) => void;
  min?: number;
  max?: number;
}

// Keep the editable string in the control and expose reais to the form.
export function currencyInput(node: HTMLInputElement, options: CurrencyOptions) {
  let current = options.value;

  function validate(value: typeof current) {
    const outside = value != null && (!Number.isSafeInteger(Math.round(value * 100))
      || value < (options.min ?? 0) || value > (options.max ?? Infinity));
    node.setCustomValidity(outside ? 'Informe um valor dentro do intervalo permitido.' : '');
  }

  function render(value: typeof current) {
    node.value = value == null ? '' : brl.format(value);
    validate(value);
  }

  function input(event: Event) {
    const raw = node.value;
    const negative = (options.min ?? 0) < 0 && raw.includes('-');
    const digits = raw.replace(/\D/g, '');
    // Backspacing over the last significant digit leaves only formatting zeros.
    const cleared = !digits || ((event as InputEvent).inputType?.startsWith('delete') && /^0+$/.test(digits));
    current = cleared ? undefined : Number(digits) / 100 * (negative ? -1 : 1);
    render(current);
    if (negative && cleared && raw.trim() === '-') {
      node.value = '-';
      node.setCustomValidity('Complete o valor negativo.');
    }
    node.setSelectionRange(node.value.length, node.value.length);
    options.change(current);
  }

  render(current);
  node.addEventListener('input', input);
  return {
    update(next: CurrencyOptions) {
      options = next;
      if (!Object.is(current, next.value)) {
        current = next.value;
        render(current);
      }
    },
    destroy() { node.removeEventListener('input', input); }
  };
}
