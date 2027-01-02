import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { createMemoryRouter, RouterProvider, useLocation } from 'react-router';
import type { PresetSummary, StaffMember, Student, TopologySummary } from '@/api/client';
import { useAppStore } from '@/store';
import { TooltipProvider } from '@/ui';
import { LibraryRoute } from '../LibraryRoute';

vi.mock('@/api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/client')>();
  return {
    ...actual,
    listTopologies: vi.fn(),
    listPresets: vi.fn(),
    getClassSettings: vi.fn(),
    listStudents: vi.fn(),
    listStaff: vi.fn(),
    resetStudentPassword: vi.fn(),
    removeStudent: vi.fn(),
    deleteStaff: vi.fn(),
    setStaffRole: vi.fn(),
    destroyTopology: vi.fn(),
    listLabs: vi.fn(),
    purgeLab: vi.fn(),
    reconcileLabs: vi.fn(),
    getExerciseProgress: vi.fn(),
    deleteTopology: vi.fn(),
  };
});
const api = await import('@/api/client');

const topo = (id: string, name: string, extra: Partial<TopologySummary> = {}): TopologySummary => ({
  id, name, status: 'idle', version: 1, published: false, update_available: false, holds_lab: false, tutorials: 0, exercises: 0,
  created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z', ...extra,
});
const TESS = { id: 'tess', username: 'tess' };
const student = (id: string, instructor = TESS, extra: Partial<Student> = {}): Student => ({
  id, username: id, created_at: '2026-11-01T00:00:00Z', labs: [], topology_count: 0, submitted: 0, last_seen_at: null, instructor, ...extra,
});
const member = (id: string, extra: Partial<StaffMember> = {}): StaffMember => ({
  id, username: id, role: 'instructor', env_managed: false, must_change_password: false, created_at: '2026-11-01T00:00:00Z',
  last_seen_at: null, student_count: 0, signup_open: false, topology_count: 0, labs: [], ...extra,
});

const byTess = { owner: { id: 'tess', username: 'tess', role: 'instructor' as const } };
const LESSON = topo('l1', 'ICS lesson', { published: true, ...byTess });
const DRAFT = topo('d1', 'Draft', { status: 'deployed', holds_lab: true, updated_at: '2026-11-02T00:00:00Z', ...byTess });
const ALICE = topo('a1', 'Firewall test', { owner: { id: 'alice', username: 'alice', role: 'student' } });
const PRESETS: PresetSummary[] = [{ id: 'two-subnet-demo', name: 'Two-Subnet Demo', description: 'Two LANs', scenario_count: 0, site_count: 1, tutorial_count: 1, exercise_count: 1 }];

function Where() {
  const { search } = useLocation();
  return <output data-testid="search">{search}</output>;
}

async function renderLibrary(url = '/') {
  const router = createMemoryRouter(
    [{ path: '/', element: <><LibraryRoute /><Where /></> }, { path: '/t/:id', element: <Where /> }],
    { initialEntries: [url] },
  );
  render(<TooltipProvider><RouterProvider router={router} /></TooltipProvider>);
  await act(async () => {}); // the first loads
}

const rail = () => screen.getByRole('navigation', { name: 'Library sections' });
const railItems = () => within(rail()).getAllByRole('button').map((b) => b.textContent);
const search = () => screen.getByTestId('search').textContent;
const heading = () => screen.getByRole('heading', { level: 1 }).textContent;

function signIn(role: 'admin' | 'instructor' | 'student' | null) {
  const id = role === 'student' ? 'alice' : role === 'instructor' ? 'tess' : 'root';
  useAppStore.setState({
    authRequired: role !== null,
    user: role ? { id, username: id, role, must_change_password: false, env_managed: role === 'admin' } : null,
    libraryLayout: 'grid',
    librarySort: 'recent',
  });
}

const press = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }));
/** Open an item of a "⋯" menu. */
async function choose(menu: string, item: string) {
  fireEvent.keyDown(screen.getByRole('button', { name: menu }), { key: 'Enter' });
  fireEvent.click(await screen.findByRole('menuitem', { name: item }));
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.listTopologies).mockResolvedValue([LESSON, DRAFT, ALICE]);
  vi.mocked(api.listPresets).mockResolvedValue({ presets: PRESETS });
  vi.mocked(api.getClassSettings).mockResolvedValue({ signup_open: true, join_code: 'ABC123' } as Awaited<ReturnType<typeof api.getClassSettings>>);
  vi.mocked(api.listStudents).mockResolvedValue({ max_labs: 1, students: [student('alice'), student('bob')] });
  vi.mocked(api.listStaff).mockResolvedValue([member('root', { role: 'admin', env_managed: true }), member('tess', { student_count: 2 })]);
});

describe('LibraryRoute', () => {
  it('gives an admin a Staff section, each member with their own topologies', async () => {
    signIn('admin');
    await renderLibrary('/?s=staff');
    // The staff are listed under Staff in the rail while it is open.
    expect(railItems()).toEqual(['Running1', 'My topologies0', 'Lessons0', 'Students2', 'Staff2', 'root0', 'tess2', 'Presets1']);
    const table = screen.getByRole('table');
    const names = within(table).getAllByRole('row').slice(1).map((r) => within(r).getAllByRole('cell')[0].textContent);
    expect(names).toEqual(['root(you)Adminenvironment', 'tessInstructor']);
    fireEvent.click(within(table).getByRole('button', { name: 'tess' }));
    expect(search()).toBe('?s=staff&u=tess');
    expect(screen.getByText('Draft')).toBeInTheDocument();
    // Her students are one click away, filtered to her class.
    fireEvent.click(screen.getByRole('button', { name: /2 students/ }));
    expect(search()).toBe('?s=students&i=tess');
    expect(screen.queryByRole('columnheader', { name: 'Instructor' })).not.toBeInTheDocument();
  });

  it('gives an admin every class back after Live, which is about one', async () => {
    signIn('admin');
    const tab = (name: string) => act(async () => { fireEvent.mouseDown(screen.getByRole('tab', { name }), { button: 0 }); });
    await renderLibrary('/?s=students');
    await tab('Live');
    expect(search()).toBe('?s=students&i=tess&live=1');
    await tab('Everyone');
    expect(search()).toBe('?s=students');
  });

  it('shows an admin every class, with an Instructor column', async () => {
    signIn('admin');
    vi.mocked(api.listStudents).mockResolvedValue({ max_labs: 1, students: [student('alice'), student('dana', { id: 'root', username: 'root' })] });
    await renderLibrary('/?s=students');
    expect(screen.getByRole('columnheader', { name: 'Instructor' })).toBeInTheDocument();
    const rows = within(screen.getByRole('table')).getAllByRole('row').slice(1).map((r) => within(r).getAllByRole('cell').slice(0, 2).map((c) => c.textContent));
    expect(rows).toEqual([['alice', 'tess'], ['dana', 'root']]);
  });

  it('shows who is on an older version of the lesson being followed', async () => {
    signIn('instructor');
    const copyOf = (who: string, extra: Partial<TopologySummary> = {}) =>
      topo(`c-${who}`, 'ICS lesson', { owner: { id: who, username: who, role: 'student' }, source_id: 'l1', ...extra });
    const old = copyOf('alice', { status: 'deployed', holds_lab: true, update_available: true, update: { kind: 'lab', parts: [], id: 'u1' } });
    vi.mocked(api.listTopologies).mockResolvedValue([LESSON, old, copyOf('bob')]);
    await renderLibrary('/?s=students&lesson=l1');
    const lessonCells = within(screen.getByRole('table')).getAllByRole('row').slice(1).map((r) => within(r).getAllByRole('cell')[1].textContent);
    expect(lessonCells).toEqual(['deployedolder version', 'idle']);
    expect(screen.getByText('2 of 2 started · 1 running · 1 on an older version')).toBeInTheDocument();
  });

  it('gives an instructor every section but Staff, opening on their own topologies', async () => {
    signIn('instructor');
    await renderLibrary();
    expect(railItems()).toEqual(['Running1', 'My topologies2', 'Lessons1', 'Students2', 'Presets1']);
    expect(heading()).toContain('My topologies');
    expect(screen.getByText('Draft')).toBeInTheDocument();
    expect(screen.queryByText('Firewall test')).not.toBeInTheDocument(); // a student's
  });

  it('gives a student their lessons first, and no Running or Students', async () => {
    signIn('student');
    vi.mocked(api.listTopologies).mockResolvedValue([LESSON, ALICE]);
    await renderLibrary();
    expect(railItems()).toEqual(['Lessons1', 'My topologies1', 'Presets1']);
    expect(heading()).toContain('Lessons');
    expect(screen.getByText('ICS lesson')).toBeInTheDocument();
  });

  it('keeps the section in the URL and opens a student from the table', async () => {
    signIn('instructor');
    await renderLibrary();
    fireEvent.click(within(rail()).getByRole('button', { name: /Students/ }));
    expect(search()).toBe('?s=students');
    const table = screen.getByRole('table');
    expect(within(table).getAllByRole('row').slice(1).map((r) => within(r).getAllByRole('cell')[0].textContent)).toEqual(['alice', 'bob']);
    // The students are listed under Students in the rail too.
    expect(within(rail()).getByRole('button', { name: /alice/ })).toBeInTheDocument();
    fireEvent.click(within(table).getByRole('button', { name: 'alice' }));
    expect(search()).toBe('?s=students&u=alice');
    expect(heading()).toBe('alice');
    expect(screen.getByText('Firewall test')).toBeInTheDocument();
  });

  it('searches the section, shows matches per section, and clears', async () => {
    signIn('instructor');
    await renderLibrary();
    fireEvent.change(screen.getByRole('textbox', { name: 'Search the library' }), { target: { value: 'firewall' } });
    expect(search()).toBe('?q=firewall');
    expect(railItems()).toEqual(['Running0', 'My topologies0', 'Lessons0', 'Students1', 'Presets0']);
    expect(screen.getByText('Nothing matches')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    expect(search()).toBe('');
    expect(screen.getByText('Draft')).toBeInTheDocument();
  });

  it('switches to the list layout and remembers it', async () => {
    signIn(null);
    vi.mocked(api.listTopologies).mockResolvedValue([LESSON, DRAFT]);
    await renderLibrary();
    expect(railItems()).toEqual(['Running1', 'Saved topologies2', 'Presets1']);
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'List' }));
    expect(useAppStore.getState().libraryLayout).toBe('list');
    expect(JSON.parse(localStorage.getItem('ae3gis.ui') ?? '{}').state.libraryLayout).toBe('list');
    expect(within(screen.getByRole('table')).getByText('Draft')).toBeInTheDocument();
  });

  it('starts from a preset in the New menu', async () => {
    signIn(null);
    vi.mocked(api.listTopologies).mockResolvedValue([]);
    await renderLibrary();
    fireEvent.keyDown(screen.getByRole('button', { name: 'More ways to start' }), { key: 'Enter' });
    const fromPreset = await screen.findByRole('menuitem', { name: /From preset/ });
    fireEvent.keyDown(fromPreset, { key: 'ArrowRight' });
    expect(await screen.findByRole('menuitem', { name: 'Two-Subnet Demo' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: /Import JSON/ })).toBeInTheDocument();
  });

  it('asks before resetting a password, then shows the temporary one', async () => {
    signIn('instructor');
    vi.mocked(api.resetStudentPassword).mockResolvedValue({ password: 'temp-pw-1' });
    await renderLibrary('/?s=students');
    const reset = () => fireEvent.click(screen.getByRole('button', { name: "Reset alice's password" }));
    reset();
    const ask = within(screen.getByRole('dialog', { name: 'Reset alice’s password?' }));
    fireEvent.click(ask.getByRole('button', { name: 'Cancel' }));
    expect(api.resetStudentPassword).not.toHaveBeenCalled();
    reset();
    fireEvent.click(screen.getByRole('button', { name: 'Reset password' }));
    expect(await screen.findByText('temp-pw-1')).toBeInTheDocument();
    expect(api.resetStudentPassword).toHaveBeenCalledExactlyOnceWith('alice');
  });

  it('keeps a temporary password on screen until Done, and copies it', async () => {
    signIn('instructor');
    vi.mocked(api.resetStudentPassword).mockResolvedValue({ password: 'temp-pw-1' });
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('navigator', Object.assign(Object.create(navigator), { clipboard: { writeText } }));
    await renderLibrary('/?s=students');
    press("Reset alice's password");
    press('Reset password');
    const code = await screen.findByText('temp-pw-1');
    fireEvent.keyDown(code, { key: 'Escape' });
    fireEvent.pointerDown(document.body);
    expect(screen.getByText('temp-pw-1')).toBeInTheDocument();
    press('Copy the temporary password');
    expect(writeText).toHaveBeenCalledExactlyOnceWith('temp-pw-1');
    press('Done');
    expect(screen.queryByText('temp-pw-1')).not.toBeInTheDocument();
    vi.unstubAllGlobals();
  });

  it('says before removing a student that their lab runs, and what they handed in goes', async () => {
    signIn('instructor');
    const lab = topo('a1', 'Firewall test', { status: 'deployed', holds_lab: true, owner: { id: 'alice', username: 'alice', role: 'student' } });
    vi.mocked(api.listTopologies).mockResolvedValue([lab]);
    vi.mocked(api.listStudents).mockResolvedValue({ max_labs: 1, students: [student('alice', TESS, { submitted: 2 }), student('bob')] });
    await renderLibrary('/?s=students');
    press('Remove alice');
    const dialog = within(screen.getByRole('dialog', { name: 'Remove alice?' }));
    expect(dialog.getByText(/their work on the 2 exercises they handed in/)).toBeInTheDocument();
    expect(dialog.getByText('Their lab “Firewall test” is running. Destroy it first.')).toBeInTheDocument();
    expect(dialog.getByRole('button', { name: 'Remove' })).toBeDisabled();
    // The same question as everywhere, from here.
    fireEvent.click(dialog.getByRole('button', { name: 'Destroy lab…' }));
    vi.mocked(api.listTopologies).mockResolvedValue([{ ...lab, status: 'idle', holds_lab: false }]);
    const ask = within(screen.getByRole('dialog', { name: 'Destroy this lab?' }));
    expect(ask.getByText('alice’s “Firewall test”')).toBeInTheDocument();
    await act(async () => { fireEvent.click(ask.getByRole('button', { name: 'Destroy' })); });
    expect(api.destroyTopology).toHaveBeenCalledWith('a1', { save: false });
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }));
    expect(api.removeStudent).toHaveBeenCalledWith('alice');
    await act(async () => {});
    press('Remove bob');
    expect(screen.getByRole('dialog', { name: 'Remove bob?' })).not.toHaveTextContent(/handed in|running/);
  });

  it('doesn’t offer to delete a topology whose lab runs', async () => {
    signIn('instructor');
    await renderLibrary('/?s=running');
    await choose('More', 'Delete');
    await act(async () => {});
    const dialog = within(screen.getByRole('dialog', { name: 'Delete topology' }));
    expect(dialog.getByText('Its lab is running. Destroy it first.')).toBeInTheDocument();
    expect(dialog.getByRole('button', { name: 'Delete' })).toBeDisabled();
  });

  it('shows an admin the sign-up of the class on screen, and none for every class', async () => {
    signIn('admin');
    vi.mocked(api.listStudents).mockResolvedValue({ max_labs: 1, students: [] });
    vi.mocked(api.listTopologies).mockResolvedValue([]);
    vi.mocked(api.getClassSettings).mockImplementation(async (of) => ({ signup_open: of === 'tess', join_code: of === 'tess' ? 'TESS-1' : null, tutor_enabled: false }));
    vi.mocked(api.listStaff).mockResolvedValue([member('root', { role: 'admin' }), member('tess'), member('vic')]);
    await renderLibrary('/?s=students');
    expect(screen.queryByText(/Sign-up closed|Class settings/)).not.toBeInTheDocument();
    expect(screen.getByText(/Pick a class above/)).toBeInTheDocument();
    fireEvent.keyDown(screen.getByRole('combobox', { name: 'Class' }), { key: 'Enter' });
    expect(screen.getByRole('option', { name: 'vic' })).toBeInTheDocument(); // no students, sign-up closed
    cleanup();
    await renderLibrary('/?s=students&i=tess');
    expect(screen.getByText('TESS-1')).toBeInTheDocument();
    expect(screen.getByText(/Sign-up is open: share the join code TESS-1/)).toBeInTheDocument();
    cleanup();
    await renderLibrary('/?s=students&i=root');
    expect(api.getClassSettings).toHaveBeenLastCalledWith(null); // their own
    expect(screen.getByText('Sign-up closed')).toBeInTheDocument();
    expect(screen.getByText(/Open Class settings to let students join/)).toBeInTheDocument();
  });

  it('asks who takes over, and says what becomes of the join code', async () => {
    signIn('admin');
    vi.mocked(api.listStaff).mockResolvedValue([
      member('root', { role: 'admin', env_managed: true }),
      member('tess', { student_count: 2, join_code: 'TESS-1', signup_open: true }),
      member('uma', { join_code: 'UMA-1' }),
      member('vic'),
    ]);
    await renderLibrary('/?s=staff');
    await choose('Manage tess', 'Remove…');
    const dialog = screen.getByRole('dialog', { name: 'Remove tess?' });
    const remove = within(dialog).getByRole('button', { name: 'Remove' });
    expect(remove).toBeDisabled(); // nobody is suggested
    const pick = async (name: string) => {
      fireEvent.keyDown(within(dialog).getByRole('combobox'), { key: 'Enter' });
      fireEvent.click(await screen.findByRole('option', { name }));
    };
    await pick('uma');
    expect(dialog).toHaveTextContent('Their join code TESS-1 stops working. New students need uma’s: UMA-1 (sign-up is closed now).');
    await pick('root (you)');
    expect(dialog).toHaveTextContent('Their join code TESS-1 goes along and keeps working. Sign-up stays open.');
    fireEvent.click(remove);
    expect(api.deleteStaff).toHaveBeenCalledWith('tess', 'root');
    await act(async () => {});
    // Nothing to hand over: no question.
    await choose('Manage vic', 'Remove…');
    const vic = within(screen.getByRole('dialog', { name: 'Remove vic?' }));
    expect(vic.queryByRole('combobox')).not.toBeInTheDocument();
    fireEvent.click(vic.getByRole('button', { name: 'Remove' }));
    expect(api.deleteStaff).toHaveBeenLastCalledWith('vic', undefined);
    await act(async () => {});
  });

  it('says what an admin may do before making one', async () => {
    signIn('admin');
    await renderLibrary('/?s=staff');
    await choose('Manage tess', 'Make admin…');
    const dialog = within(screen.getByRole('dialog', { name: 'Make tess an admin?' }));
    expect(api.setStaffRole).not.toHaveBeenCalled();
    fireEvent.click(dialog.getByRole('button', { name: 'Make admin' }));
    expect(api.setStaffRole).toHaveBeenCalledWith('tess', 'admin');
    await act(async () => {});
  });

  it('marks what a staff member published', async () => {
    signIn('admin');
    await renderLibrary('/?s=staff&u=tess');
    expect(screen.getAllByText('Published')).toHaveLength(1);
  });

  it('destroys a topology’s lab from the labs on this host like anywhere, and removes only leftovers', async () => {
    signIn('admin');
    const row = { machines: ['a', 'b'], running: 2, total: 2, user_prefix: 'u' };
    vi.mocked(api.listLabs).mockResolvedValue({
      labs: [
        { ...row, lab_hash: 'h1', classification: 'tracked', topology_id: 'd1', topology_name: 'Draft', topology_status: 'deployed', owner: byTess.owner, exercise: 'Close telnet' },
        { ...row, lab_hash: 'h2', classification: 'orphan' },
      ],
      stale: [{ topology_id: 's1', topology_name: 'Ghost', lab_hash: 'h3' }],
    });
    vi.mocked(api.reconcileLabs).mockResolvedValue({ reset: 1, orphans: 1 });
    await renderLibrary();
    press('Labs on this host');
    await act(async () => {});
    const labs = within(screen.getByRole('dialog', { name: 'Labs on this host' }));
    const [tracked, leftover] = labs.getAllByRole('row').slice(1).map((r) => within(r));
    expect(tracked.getByText('In the exercise “Close telnet”')).toBeInTheDocument();
    fireEvent.click(tracked.getByRole('button', { name: 'Destroy the lab of tess’s “Draft”…' }));
    const ask = within(screen.getByRole('dialog', { name: 'Destroy this lab?' }));
    expect(ask.getByText('tess’s “Draft”')).toBeInTheDocument();
    expect(ask.getByText(/in the middle of the exercise “Close telnet”/)).toBeInTheDocument();
    fireEvent.click(ask.getByRole('button', { name: 'Save & destroy' }));
    await act(async () => {});
    expect(api.destroyTopology).toHaveBeenCalledWith('d1', { save: true });
    expect(leftover.getByText('leftover')).toBeInTheDocument();
    fireEvent.click(leftover.getByRole('button', { name: 'Remove…' }));
    expect(api.purgeLab).not.toHaveBeenCalled();
    fireEvent.click(within(screen.getByRole('dialog', { name: 'Remove this leftover lab?' })).getByRole('button', { name: 'Remove' }));
    await act(async () => {});
    expect(api.purgeLab).toHaveBeenCalledExactlyOnceWith('h2');
    expect(labs.getByText(/It stops and deletes nothing/)).toBeInTheDocument();
    fireEvent.click(labs.getByRole('button', { name: 'Mark as not running' }));
    await act(async () => {});
    expect(api.reconcileLabs).toHaveBeenCalledOnce();
  });

  it('has the results of a lesson on its card, and says what ending it takes along', async () => {
    signIn('instructor');
    const results = { submitted: 4, to_read: 2, exercises: [{ id: 'e1', title: 'First', submitted: 4, to_read: 0 }, { id: 'e2', title: 'Second', submitted: 3, to_read: 2 }] };
    const copy = topo('c1', 'ICS lesson', { owner: { id: 'alice', username: 'alice', role: 'student' }, source_id: 'l1' });
    vi.mocked(api.listTopologies).mockResolvedValue([{ ...LESSON, exercises: 2, results }, copy]);
    vi.mocked(api.getExerciseProgress).mockResolvedValue({ id: 'e2', title: 'Second', time_limit_min: null, goals: [], students: [] });
    await renderLibrary('/?s=lessons');
    fireEvent.click(screen.getByRole('button', { name: '2 to read' }));
    // Straight to the exercise with something to read.
    expect(await screen.findByRole('dialog', { name: 'Second' })).toBeInTheDocument();
    expect(api.getExerciseProgress).toHaveBeenCalledWith('e2');
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    await act(async () => {});
    fireEvent.keyDown(screen.getByRole('button', { name: 'More' }), { key: 'Enter' });
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Stop publishing' }));
    expect(screen.getByRole('dialog')).toHaveTextContent(/Results stay/);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    fireEvent.keyDown(screen.getByRole('button', { name: 'More' }), { key: 'Enter' });
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }));
    expect(screen.getByRole('dialog')).toHaveTextContent(/Its exercises go too, with every student’s answers/);
  });

  it('forgets a topology it deletes, so the editor doesn’t go on asking for it', async () => {
    signIn('instructor');
    const submission = { topology_id: 'l1', exercise_id: 'e1', title: 'First', user_id: 'alice', username: 'alice', number: 1 };
    vi.mocked(api.listTopologies).mockResolvedValue([topo('o1', 'alice: First', { ...byTess, submission })]);
    vi.mocked(api.deleteTopology).mockResolvedValue(undefined);
    useAppStore.setState({ backendId: 'o1' });
    await renderLibrary('/?s=mine');
    fireEvent.keyDown(screen.getByRole('button', { name: 'More' }), { key: 'Enter' });
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Delete' }));
    expect(screen.getByRole('dialog')).toHaveTextContent(/what they submitted stays in the results/);
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    await act(async () => {});
    expect(api.deleteTopology).toHaveBeenCalledWith('o1');
    expect(useAppStore.getState().backendId).toBeNull();
  });

  it('says what there is to do in a lesson', async () => {
    signIn('student');
    vi.mocked(api.listTopologies).mockResolvedValue([topo('l1', 'ICS lesson', { published: true, ...byTess, tutorials: 1, exercises: 2 }), topo('l2', 'Bare', { published: true, ...byTess })]);
    await renderLibrary('/?s=lessons');
    expect(screen.getAllByText(/tutorial|exercise/).map((e) => e.textContent)).toEqual(['1 tutorial · 2 exercises']);
  });

  it('shows what a preset brings along, and staff its guide', async () => {
    signIn('instructor');
    vi.mocked(api.listPresets).mockResolvedValue({ presets: [{ ...PRESETS[0], guide_url: 'https://example.org/guide' }] });
    await renderLibrary('/?s=presets');
    expect(screen.getByText('1 tutorial · 1 exercise')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Guide' })).toHaveAttribute('href', 'https://example.org/guide');
    expect(screen.queryByText('Show more')).not.toBeInTheDocument(); // it fits
  });
});
