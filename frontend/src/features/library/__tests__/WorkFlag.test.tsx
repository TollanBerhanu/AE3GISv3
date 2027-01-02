import { expect, it } from 'vitest';
import { render } from '@testing-library/react';
import { WorkFlag } from '../TopologyCard';

const work = (over: object = {}) => ({ handed_in: 0, in_progress: 0, met: 0, total: 0, feedback: 0, ...over });
const says = (w: ReturnType<typeof work> | null, exercises = 1) => render(<WorkFlag work={w} exercises={exercises} />).container.textContent;

it('tells a student how far they are with a lesson, and first of all what is new', () => {
  expect(says(null)).toBe('');
  expect(says(work({ in_progress: 1 }))).toBe('In progress');
  expect(says(work({ handed_in: 1, met: 5, total: 6 }))).toBe('Submitted, 5/6 met');
  expect(says(work({ handed_in: 1, met: 5, total: 6 }), 3)).toBe('1 of 3 submitted');
  expect(says(work({ handed_in: 1, in_progress: 1, feedback: 1 }), 3)).toBe('New feedback');
});
