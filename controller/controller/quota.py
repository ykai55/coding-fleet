import json
import os
import re
import subprocess


class QuotaError(Exception):
    pass


class XFSQuota:
    def __init__(self, settings):
        self.settings = settings

    def run(self, args):
        try:
            result = subprocess.run(args, capture_output=True, text=True, timeout=30,
                                    env={'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'LC_ALL': 'C'})
        except (OSError, subprocess.TimeoutExpired):
            raise QuotaError('XFS tools unavailable or timed out; install xfsprogs/util-linux and verify mounts') from None
        # xfs_quota can print failures while exiting zero.
        if result.returncode or result.stderr.strip():
            raise QuotaError('XFS command failed; verify CAP_SYS_ADMIN, XFS device visibility and prjquota mount')
        return result.stdout

    def command(self, command):
        return self.run(['xfs_quota', '-x', '-D', '/dev/null', '-P', '/dev/null',
                         '-c', command, str(self.settings.data_root)])

    def preflight(self):
        info = json.loads(self.run(['findmnt', '-J', '-T', str(self.settings.data_root),
                                    '-o', 'TARGET,FSTYPE,OPTIONS']))['filesystems'][0]
        if info['fstype'] != 'xfs':
            raise QuotaError('DATA_ROOT must be XFS on the Linux Docker host, mounted at the same absolute controller path')
        users = self.settings.data_root / 'users'
        if users.exists() and os.stat(users).st_dev != os.stat(self.settings.data_root).st_dev:
            raise QuotaError('Users tree must reside on the DATA_ROOT XFS filesystem')
        with open('/proc/self/mountinfo') as stream:
            for line in stream:
                target = line.split()[4]
                if target == str(users) or target.startswith(str(users) + '/'):
                    raise QuotaError('Nested mounts under DATA_ROOT/users bypass tree quotas; remove them before provisioning')
        options = set(info['options'].split(','))
        if not options.intersection({'prjquota', 'pquota'}) or 'pqnoenforce' in options:
            raise QuotaError('Mount DATA_ROOT XFS with prjquota accounting and enforcement; pqnoenforce is insufficient')
        state = self.command('state -p')
        if not re.search(r'Accounting:\s+ON', state) or not re.search(r'Enforcement:\s+ON', state):
            raise QuotaError('XFS project quota accounting AND enforcement must be ON')
        with open('/proc/self/status') as stream:
            caps = re.search(r'^CapEff:\s+([0-9a-f]+)', stream.read(), re.M)
        effective = int(caps[1], 16) if caps else 0
        required = (1 << 21) | (1 << 0) | (1 << 3)
        if effective & required != required or not effective & ((1 << 1) | (1 << 2)):
            raise QuotaError('Controller requires CAP_SYS_ADMIN, CHOWN, FOWNER and DAC_READ_SEARCH (or DAC_OVERRIDE) for XFS trees')

    def usage(self, project_id, inode=False):
        kind = 'i' if inode else 'b'
        output = self.command(f'report -p -{kind} -n -N -L {project_id} -U {project_id}')
        for line in output.splitlines():
            fields = line.split()
            if len(fields) >= 4 and fields[0].lstrip('#') == str(project_id):
                try:
                    used, soft, hard = map(int, fields[1:4])
                except ValueError:
                    break
                scale = 1 if inode else 1024
                return used * scale, hard * scale
        raise QuotaError('Cannot read numeric XFS project quota counters; verify project quota setup')

    def assert_available(self, project_id):
        for kind in ('b', 'i'):
            output = self.command(f'report -p -{kind} -n -N -L {project_id} -U {project_id}')
            if output.strip():
                raise QuotaError('Reserved project ID already has quota accounting entries; allocate an exclusive unused PROJECT_ID range')

    def provision(self, record, root, initialize):
        self.preflight()
        project_id = record['project_id']
        if initialize:
            # Only controller-owned trees are accepted. Existing data is never removed.
            self.command(f'project -s -p {root} {project_id}')
            output = self.command(f'project -c -p {root} {project_id}')
            lines = [line for line in output.splitlines() if line.strip()]
            if (not any(line.startswith('Processed 1 ') for line in lines)
                    or any(not line.startswith(('Checking project ', 'Processed 1 ')) for line in lines)):
                raise QuotaError('Project tree verification failed; inspect ownership before retrying')
        limit = record['disk_gb'] * 1024 ** 3
        self.command(f'limit -p bsoft=0 bhard={limit} isoft=0 ihard={self.settings.inode_limit} {project_id}')
        _, actual = self.usage(project_id)
        if actual != limit:
            raise QuotaError('XFS byte hard quota readback differs from desired limit')
        if self.settings.inode_limit and self.usage(project_id, inode=True)[1] != self.settings.inode_limit:
            raise QuotaError('XFS inode hard quota readback differs from desired limit')
