import { useState } from 'react';
import * as api from '@/api/client';
import { Button, Dialog, Field, Input, Select } from '@/ui';
import { ResetPasswordDialog } from '@/features/class/ResetPasswordDialog';
import { TemporaryPasswordDialog } from '@/features/class/TemporaryPasswordDialog';
import type { StaffRow } from '@/features/library/model';
import type { StaffRef, StaffState } from './useStaff';

const ROLE_OPTIONS: { value: api.StaffRole; label: string }[] = [
  { value: 'instructor', label: 'Instructor: their own topologies and class' },
  { value: 'admin', label: 'Admin: everything, this host and the staff too' },
];

function AddStaffForm({ staff }: { staff: StaffState }) {
  const [username, setUsername] = useState('');
  const [role, setRole] = useState<api.StaffRole>('instructor');
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await staff.add(username.trim(), role);
    } catch (err) {
      setError(api.errorMessage(err));
    }
  };
  return (
    <form onSubmit={(e) => void submit(e)} className="flex flex-col gap-3">
      <Field label="Username" hint="3–32 characters: letters, digits, “.”, “_” or “-”">
        {(ctl) => <Input {...ctl} value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="off" autoFocus />}
      </Field>
      <Field label="Role">
        {(ctl) => <Select id={ctl.id} value={role} onValueChange={setRole} options={ROLE_OPTIONS} />}
      </Field>
      {error ? <p role="alert" className="text-xs text-danger">{error}</p> : null}
      <div className="flex justify-end gap-2 pt-1">
        <Button type="button" variant="ghost" onClick={() => staff.setPending(null)}>Cancel</Button>
        <Button type="submit" variant="primary" loading={staff.busy === 'add'} disabled={!username.trim()}>Add</Button>
      </div>
    </form>
  );
}

function AddStaffDialog({ staff }: { staff: StaffState }) {
  const open = staff.pending?.kind === 'add';
  return (
    <Dialog open={open} onOpenChange={(o) => !o && staff.setPending(null)} title="Add staff" description="They get a temporary password to sign in with, then choose their own." size="sm">
      {/* Mounted per opening, so each starts empty. */}
      {open ? <AddStaffForm staff={staff} /> : null}
    </Dialog>
  );
}

const counted = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** What becomes of the join code students still have from the one who leaves. */
function JoinCode({ row, heir, you }: { row: StaffRow; heir: StaffRow; you: boolean }) {
  const code = <code className="font-mono text-fg">{row.joinCode}</code>;
  if (!heir.joinCode) {
    return <p className="text-fg-muted">Their join code {code} goes along and keeps working. Sign-up stays {row.signupOpen ? 'open' : 'closed'}.</p>;
  }
  return (
    <p className="rounded-md bg-warning-soft px-3 py-2 text-warning">
      Their join code {code} stops working. New students need {you ? 'yours' : `${heir.username}’s`}: <code className="font-mono text-fg">{heir.joinCode}</code>{heir.signupOpen ? '' : ' (sign-up is closed now)'}.
    </p>
  );
}

function RemoveStaffForm({ staff, member, rows, meId }: {
  staff: StaffState;
  member: StaffRef;
  rows: StaffRow[];
  meId: string | null | undefined;
}) {
  const [heirId, setHeirId] = useState<string>();
  const heirs = rows.filter((r) => r.id !== member.id);
  const heir = heirs.find((r) => r.id === heirId) ?? null;
  const row = rows.find((r) => r.id === member.id);
  // Nothing to hand over: nobody has to take it.
  const nothing = !!row && !row.topologies.length && !row.studentCount && !row.joinCode;
  return (
    <div className="flex flex-col gap-3 text-xs">
      {nothing ? <p className="text-fg-muted">They have no topologies and no students.</p> : (
        <Field label="Who takes over their work?" hint={row ? `${counted(row.topologies.length, 'topology', 'topologies')} (running labs keep running) and ${counted(row.studentCount, 'student', 'students')}.` : undefined}>
          {(ctl) => (
            <Select
              id={ctl.id}
              value={heirId}
              onValueChange={setHeirId}
              placeholder="Choose someone"
              options={heirs.map((r) => ({ value: r.id, label: r.id === meId ? `${r.username} (you)` : r.username }))}
            />
          )}
        </Field>
      )}
      {row?.studentCount && heir?.studentCount ? (
        <p className="text-fg-muted">The two classes become one: all {row.studentCount + heir.studentCount} students then see {heir.id === meId ? 'your' : `${heir.username}’s`} lessons, these included.</p>
      ) : null}
      {row?.joinCode && heir ? <JoinCode row={row} heir={heir} you={heir.id === meId} /> : null}
      <div className="flex justify-end gap-2 pt-1">
        <Button variant="ghost" onClick={() => staff.setPending(null)}>Cancel</Button>
        <Button
          variant="danger"
          disabled={!heir && !nothing}
          loading={staff.busy === `rm:${member.id}`}
          onClick={() => void staff.remove(member, heir)}
        >
          Remove
        </Button>
      </div>
    </div>
  );
}

function RemoveStaffDialog({ staff, rows, meId }: { staff: StaffState; rows: StaffRow[]; meId: string | null | undefined }) {
  const pending = staff.pending?.kind === 'remove' ? staff.pending : null;
  return (
    <Dialog
      open={!!pending}
      onOpenChange={(o) => !o && staff.setPending(null)}
      title={`Remove ${pending?.member.username ?? ''}?`}
      description="Their account goes; nothing they made is destroyed."
      size="sm"
    >
      {pending ? <RemoveStaffForm key={pending.member.id} staff={staff} member={pending.member} rows={rows} meId={meId} /> : null}
    </Dialog>
  );
}

function MakeAdminDialog({ staff }: { staff: StaffState }) {
  const member = staff.pending?.kind === 'admin' ? staff.pending.member : null;
  return (
    <Dialog
      open={!!member}
      onOpenChange={(o) => !o && staff.setPending(null)}
      title={`Make ${member?.username ?? ''} an admin?`}
      size="sm"
      footer={
        <>
          <Button variant="ghost" onClick={() => staff.setPending(null)}>Cancel</Button>
          <Button variant="primary" onClick={() => member && staff.setRole(member, 'admin')}>Make admin</Button>
        </>
      }
    >
      <p className="text-xs text-fg-muted">
        They can then do everything you can: open and change everyone’s topologies and labs, every class and its students, the staff accounts, the image registries and every lab on this machine. You can make them an instructor again later.
      </p>
    </Dialog>
  );
}

/** Add, remove, make an admin, and the temporary password shown once. */
export function StaffDialogs({ staff, rows, meId }: { staff: StaffState; rows: StaffRow[]; meId: string | null | undefined }) {
  const pw = staff.pending?.kind === 'password' ? staff.pending : null;
  return (
    <>
      <AddStaffDialog staff={staff} />
      <RemoveStaffDialog staff={staff} rows={rows} meId={meId} />
      <MakeAdminDialog staff={staff} />
      <ResetPasswordDialog
        who={staff.pending?.kind === 'reset' ? staff.pending.member.username : null}
        onCancel={() => staff.setPending(null)}
        onReset={() => { if (staff.pending?.kind === 'reset') staff.resetPassword(staff.pending.member); }}
      />
      <TemporaryPasswordDialog
        open={!!pw}
        title={pw?.created ? 'Account created' : 'Temporary password'}
        who={pw ? (pw.created ? pw.member : `${pw.member}: they were signed out everywhere`) : undefined}
        password={pw?.password}
        onClose={() => staff.setPending(null)}
      />
    </>
  );
}
