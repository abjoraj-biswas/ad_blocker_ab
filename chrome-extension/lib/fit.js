/**
 * Keeps big numbers inside their box: when one is too wide, the whole group
 * gets a smaller font size, so numbers next to each other stay equally large.
 */
const groups = [];

function fit(numbers) {
  for (const n of numbers) n.style.fontSize = '';
  let scale = 1;
  for (const n of numbers) {
    const box = getComputedStyle(n.parentElement);
    const room = n.parentElement.clientWidth - parseFloat(box.paddingLeft) - parseFloat(box.paddingRight);
    const range = document.createRange();
    range.selectNodeContents(n);
    const width = range.getBoundingClientRect().width;
    if (room > 0 && width > room) scale = Math.min(scale, room / width);
  }
  if (scale === 1) return;
  for (const n of numbers) n.style.fontSize = `${Math.floor(parseFloat(getComputedStyle(n).fontSize) * scale * 10) / 10}px`;
}

/** Call after the numbers changed. */
export const fitNumbers = () => groups.forEach(fit);

/** Each argument is a selector for one group of numbers. */
export function watchNumbers(...selectors) {
  const resized = new ResizeObserver(fitNumbers);
  for (const selector of selectors) {
    const numbers = [...document.querySelectorAll(selector)];
    groups.push(numbers);
    numbers.forEach((n) => resized.observe(n.parentElement));
  }
  document.fonts.ready.then(fitNumbers);
}
