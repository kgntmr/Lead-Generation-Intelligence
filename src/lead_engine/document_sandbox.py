"""Restricted document subprocess. This is defense in depth, not a filesystem sandbox."""
import errno
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

MAX_INPUT = 10_000_000
MAX_OUTPUT = 1_500_000


def parser_environment(scratch, *, ocr=False):
    # Never inherit database/provider credentials, proxy settings, library
    # injection paths, Python path overrides, or OCR model overrides.
    return {
        'PATH': os.defpath,
        'LANG': 'C.UTF-8',
        'LC_ALL': 'C.UTF-8',
        'HOME': str(scratch),
        'TMPDIR': str(scratch),
        'OMP_THREAD_LIMIT': '1',
        'KW_PDF_OCR_ENABLED': '1' if ocr else '0',
    }


def isolate_network():
    """Linux seccomp filter inherited by native OCR/rendering children.

    Fail closed if unavailable. Deny creating or using network sockets and
    alternate process/namespace primitives; the parent closes inherited FDs.
    Does not claim filesystem isolation or a complete native-code sandbox.
    """
    if sys.platform != 'linux':
        raise RuntimeError('Linux document containment required')
    import ctypes
    lib = ctypes.CDLL('libseccomp.so.2', use_errno=True)
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_syscall_resolve_name.restype = ctypes.c_int
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    lib.seccomp_rule_add.restype = ctypes.c_int
    lib.seccomp_load.argtypes = [ctypes.c_void_p]
    lib.seccomp_load.restype = ctypes.c_int
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    lib.seccomp_release.restype = None
    ctx = lib.seccomp_init(0x7fff0000)  # SCMP_ACT_ALLOW
    if not ctx:
        raise RuntimeError('Document seccomp initialization failed')
    deny = 0x00050000 | errno.EPERM
    try:
        for name in ('socket', 'socketpair', 'socketcall', 'connect', 'bind',
                     'listen', 'accept', 'accept4', 'sendto', 'sendmsg',
                     'sendmmsg', 'recvfrom', 'recvmsg', 'recvmmsg',
                     'io_uring_setup', 'io_uring_enter', 'io_uring_register',
                     'ptrace', 'process_vm_readv', 'process_vm_writev',
                     'pidfd_getfd', 'setns', 'unshare', 'mount', 'bpf'):
            nr = lib.seccomp_syscall_resolve_name(name.encode('ascii'))
            if nr >= 0 and lib.seccomp_rule_add(ctx, deny, nr, 0) != 0:
                raise RuntimeError('Document seccomp rule failed')
        if lib.seccomp_load(ctx) != 0:
            raise RuntimeError('Document seccomp activation failed')
    finally:
        lib.seccomp_release(ctx)


def parse_document(raw, kind):
    if kind not in {'pdf', 'office_xml'} or len(raw) > MAX_INPUT:
        raise ValueError('Document input limit')
    ocr = kind == 'pdf' and os.environ.get('KW_PDF_OCR_ENABLED') == '1'
    with tempfile.TemporaryDirectory(prefix='kw-document-') as scratch:
        # Private scratch and a regular-file stdout permit bounded output
        # without collecting an arbitrarily large pipe into parent memory.
        output = Path(scratch) / 'result.json'
        with output.open('wb') as stream:
            try:
                proc = subprocess.run(
                    [sys.executable, '-I', '-m', 'lead_engine.document_text', kind],
                    input=raw, stdout=stream, stderr=subprocess.DEVNULL,
                    env=parser_environment(scratch, ocr=ocr), cwd=scratch,
                    close_fds=True, timeout=24 if ocr else 12, check=False,
                )
            except subprocess.TimeoutExpired:
                raise ValueError('Document extraction timed out') from None
        if proc.returncode or output.stat().st_size > MAX_OUTPUT:
            raise ValueError('Document extraction rejected')
        try:
            result = json.loads(output.read_bytes())
        except (ValueError, UnicodeError):
            raise ValueError('Invalid document extraction result') from None
        if not isinstance(result, list) or len(result) > 3000 or any(
            not isinstance(row, list) or len(row) != 2 or
            not all(isinstance(value, str) for value in row) for row in result
        ) or sum(len(row[1]) for row in result) > 200000:
            raise ValueError('Invalid document extraction result')
        return result
