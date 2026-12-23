"""Small stdlib bindings to local OS facilities absent from Python's os module."""
import ctypes as c
import errno
import hashlib
import os
import stat
import struct
import sys


LIBC = c.CDLL(None, use_errno=True)


def native(name, result, *args):
    func = getattr(LIBC, name, None)
    if func is None:
        raise OSError(errno.ENOTSUP, 'Required native filesystem operation unavailable')
    func.restype = result
    func.argtypes = args
    return func


def exclusive_rename(src_fd, src, dst_fd, dst):
    # Linux renameat2(RENAME_NOREPLACE); Darwin renameatx_np(RENAME_EXCL).
    name, flag = ('renameatx_np', 4) if sys.platform == 'darwin' else ('renameat2', 1)
    fn = native(name, c.c_int, c.c_int, c.c_char_p, c.c_int, c.c_char_p, c.c_uint)
    if fn(src_fd, os.fsencode(src), dst_fd, os.fsencode(dst), flag) != 0:
        raise OSError(c.get_errno(), 'Cannot move format record without replacing an existing entry')


def exchange(src_fd, src, dst_fd, dst):
    name = 'renameatx_np' if sys.platform == 'darwin' else 'renameat2'
    fn = native(name, c.c_int, c.c_int, c.c_char_p, c.c_int, c.c_char_p, c.c_uint)
    if fn(src_fd, os.fsencode(src), dst_fd, os.fsencode(dst), 2) != 0:
        raise OSError(c.get_errno(), 'Atomic file exchange failed')


def darwin_attributes(fd):
    """Darwin has no Python fd-xattr API. Read the exact ACL and extended attributes."""
    ptr, size = c.c_void_p, c.c_size_t
    listing = native('flistxattr', c.c_ssize_t, c.c_int, ptr, size, c.c_int)
    get = native('fgetxattr', c.c_ssize_t, c.c_int, c.c_char_p, ptr, size, c.c_uint32, c.c_int)

    def fetch(fn, args, flags):
        n = fn(*args, None, 0, *flags)
        if n < 0 or n > 4 * 1024 * 1024:
            raise OSError(c.get_errno() if n < 0 else errno.EFBIG, 'Cannot inspect file policy')
        buf = c.create_string_buffer(n or 1)
        if fn(*args, buf, n, *flags) != n:
            raise OSError(errno.EAGAIN, 'File policy changed while being inspected')
        return buf.raw[:n]

    for key in sorted(fetch(listing, (fd,), (0,)).split(b'\0')):
        if key:
            yield key, fetch(get, (fd, key), (0, 0))
    acl = native('acl_get_fd', ptr, c.c_int)(fd)
    if not acl:
        if c.get_errno() == errno.ENOENT:
            return
        raise OSError(c.get_errno(), 'Cannot inspect file ACL')
    free = native('acl_free', c.c_int, ptr)
    try:
        n = c.c_ssize_t()
        text = native('acl_to_text', ptr, ptr, c.POINTER(c.c_ssize_t))(acl, c.byref(n))
        if not text:
            raise OSError(c.get_errno(), 'Cannot encode file ACL')
        try:
            yield b'', c.string_at(text, n.value)
        finally:
            free(text)
    finally:
        free(acl)


def policy_hash(fd):
    if sys.platform == 'darwin':
        attrs = darwin_attributes(fd)
    else:
        attrs = ((os.fsencode(k), os.getxattr(fd, k)) for k in sorted(os.listxattr(fd)))
    h = hashlib.sha256()
    for key, value in attrs:
        for part in (key, value):
            h.update(len(part).to_bytes(8, 'big'))
            h.update(part)
    return h.hexdigest()


def copy_policy(src, dst):
    """Give a replacement the mode, ownership, ACL and extended attributes of the original."""
    original = os.fstat(src)
    mode = stat.S_IMODE(original.st_mode)
    staged = os.fstat(dst)
    if (staged.st_uid, staged.st_gid) != (original.st_uid, original.st_gid):
        os.fchown(dst, original.st_uid, original.st_gid)
    if sys.platform == 'darwin':
        copy = native('fcopyfile', c.c_int, c.c_int, c.c_int, c.c_void_p, c.c_uint32)
        if copy(src, dst, None, 1 | 4) != 0:  # COPYFILE_ACL | COPYFILE_XATTR
            raise OSError(c.get_errno(), 'Cannot preserve file access policy')
    else:
        attrs = {k: os.getxattr(src, k) for k in os.listxattr(src)}
        inherited = set(os.listxattr(dst))
        for key in inherited:
            if key not in attrs:
                os.removexattr(dst, key)
        for key, value in attrs.items():
            if key not in inherited or os.getxattr(dst, key) != value:
                os.setxattr(dst, key, value)
    # The mode's group bits are the ACL mask. Any other mode here would change the ACL.
    os.fchmod(dst, mode)
    staged = os.fstat(dst)
    if ((stat.S_IMODE(staged.st_mode), staged.st_uid, staged.st_gid) !=
            (mode, original.st_uid, original.st_gid) or acl_grants(dst) or
            sys.platform != 'darwin' and attrs != {k: os.getxattr(dst, k) for k in os.listxattr(dst)}):
        raise OSError(errno.EACCES, 'Cannot preserve file access policy')


def linux_acl_grants(fd, ancestor=False):
    st = os.fstat(fd)
    # The access ACL mask is the group mode field. Without group write,
    # only a default ACL can carry a write grant beyond plain mode bits.
    # A default ACL applies only to entries created later, so on a folder
    # above the store it cannot change the path to an existing store.
    keys = []
    if st.st_mode & 0o022:
        keys.append('system.posix_acl_access')
    if stat.S_ISDIR(st.st_mode) and not ancestor:
        keys.append('system.posix_acl_default')
    for key in keys:
        try:
            raw = os.getxattr(fd, key)
        except OSError as exc:
            if exc.errno in (errno.ENODATA, errno.ENOTSUP):
                continue
            raise
        # Linux exposes ACLs as a version word followed by tag, permissions,
        # and ID entries. The mask limits named users and all group entries.
        entries = list(struct.iter_unpack('<HHI', raw[4:]))
        mask = next((perm for tag, perm, _ in entries if tag == 0x10), 7)
        if any(perm & 2 and (tag == 0x20 or tag in (0x02, 0x04, 0x08) and mask & 2)
               for tag, perm, _ in entries):
            return True
    return False


def acl_grants(fd, ancestor=False):
    if sys.platform == 'linux':
        return linux_acl_grants(fd, ancestor)
    if sys.platform != 'darwin':
        return False

    ptr = c.c_void_p
    get = native('acl_get_fd', ptr, c.c_int)
    entry = native('acl_get_entry', c.c_int, ptr, c.c_int, c.POINTER(ptr))
    tag = native('acl_get_tag_type', c.c_int, ptr, c.POINTER(c.c_int))
    perms = native('acl_get_permset_mask_np', c.c_int, ptr, c.POINTER(c.c_uint64))
    free = native('acl_free', c.c_int, ptr)
    c.set_errno(0)
    acl = get(fd)
    if not acl:
        if c.get_errno() == errno.ENOENT:  # No FILESEC_ACL property.
            return False
        raise OSError(c.get_errno() or errno.ENOTSUP, 'Cannot inspect access permissions')
    try:
        item, kind, mask = ptr(), c.c_int(), c.c_uint64()
        which = 0  # ACL_FIRST_ENTRY; subsequent calls use ACL_NEXT_ENTRY (-1).
        while entry(acl, which, c.byref(item)) == 0:
            which = -1
            if tag(item, c.byref(kind)) != 0 or perms(item, c.byref(mask)) != 0:
                raise OSError(c.get_errno(), 'Cannot inspect access permissions')
            if kind.value == 1:  # ACL_EXTENDED_ALLOW, including inheritable grants.
                # For ancestors only grants that permit mutation or permission
                # changes can redirect a lookup. Private objects accept no grants.
                write_mask = sum(1 << bit for bit in (2, 4, 5, 6, 8, 10, 12, 13))
                if not ancestor or mask.value & write_mask:
                    return True
        if c.get_errno() != errno.EINVAL:  # Darwin reports EINVAL at end of ACL.
            raise OSError(c.get_errno(), 'Cannot enumerate access permissions')
        return False
    finally:
        free(acl)
