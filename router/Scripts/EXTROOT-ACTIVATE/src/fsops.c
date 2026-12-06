#define _GNU_SOURCE
#include <sys/stat.h>
#include <sys/prctl.h>
#include <signal.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <sys/xattr.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stddef.h>
#include <stdint.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "hash.h"

#define INTERNAL "/overlay"
#define EXTERNAL "/tmp/wilko-r009-work/p2"
#define CALLBACK "/tmp/wilko-r009-release/prepublish.sh"
#define R "upper/etc/wilko-extroot-rollback"
#define A R "/round-006"
#define D R "/fstab.staged.sha256"
#define F "upper/etc/config/fstab"
#define CONFIG "upper/etc/config"
#define MAX_NODES 150000
#define MAX_XATTR 65536
#define MOUNT_MASK 0x1000U
static const char *records[]={"fstab.before","fstab.before.sha256","fstab.staged.sha256","network.sha256"};

static void fail(const char *message,const char *path) {
    fprintf(stderr,"HOLD fsops: %s [%s]\n",message,path); exit(1);
}
static void err(const char *path) { fail(strerror(errno),path); }
static void *allocate(size_t size) {
    void *p=calloc(1,size ? size : 1);
    if (!p) err("allocation");
    return p;
}
static char *format(const char *fmt,...) {
    va_list ap;
    char *value=NULL;
    va_start(ap,fmt);
    if (vasprintf(&value,fmt,ap)<0) err("path allocation");
    va_end(ap);
    return value;
}
static char *join(const char *base,const char *name) {
    return *base ? format("%s/%s",base,name) : format("%s",name);
}
static int by_name(const void *a,const void *b) {
    return strcmp(*(char *const *)a,*(char *const *)b);
}
typedef struct { char **items; size_t n; char *data; } Names;
static Names names_dir(const char *p) {
    DIR *dir=opendir(p); if (!dir) err(p);
    Names n={0}; size_t cap=0;
    for (;;) {
        errno=0; struct dirent *de=readdir(dir);
        if (!de) { if (errno) err(p); break; }
        if (!strcmp(de->d_name,".") || !strcmp(de->d_name,"..")) continue;
        if (n.n==cap) {
            cap=cap ? cap*2 : 16; n.items=realloc(n.items,cap*sizeof(char *));
            if (!n.items) err(p);
        }
        n.items[n.n++]=strdup(de->d_name); if (!n.items[n.n-1]) err(p);
    }
    if (closedir(dir)) err(p);
    if(n.n) qsort(n.items,n.n,sizeof(char *),by_name);
    return n;
}
static Names names_attr(const char *p) {
    ssize_t size=llistxattr(p,NULL,0); if(size<0 || size>MAX_XATTR) err(p);
    Names n={0};
    if (!size) return n;
    n.data=allocate(size); n.items=allocate((size_t)size*sizeof(char *));
    if (llistxattr(p,n.data,size)!=size) fail("xattr names changed",p);
    for (char *q=n.data;q<n.data+size;) {
        size_t len=strnlen(q,(size_t)(n.data+size-q));
        if (!len || q+len==n.data+size) fail("invalid xattr list",p);
        n.items[n.n++]=q; q+=len+1;
    }
    qsort(n.items,n.n,sizeof(char *),by_name);
    return n;
}
static void free_names(Names *n) {
    if (!n->data) for(size_t i=0;i<n->n;i++) free(n->items[i]);
    free(n->items); free(n->data);
}
static unsigned char *read_attr(const char *p,const char *name,size_t *len) {
    ssize_t n=lgetxattr(p,name,NULL,0); if(n<0 || n>MAX_XATTR) err(p);
    unsigned char *v=allocate(n);
    if(lgetxattr(p,name,v,n)!=n) fail("xattr changed",p);
    *len=(size_t)n; return v;
}
static void field(Hash *h,const void *value,size_t n) {
    uint64_t size=n; hash_add(h,&size,sizeof(size)); hash_add(h,value,n);
}
static void attrs_hash(const char *p,unsigned char out[32]) {
    Hash h=hash_init(); Names names=names_attr(p);
    for(size_t i=0;i<names.n;i++) {
        size_t size; const char *name=names.items[i];
        unsigned char *value=read_attr(p,name,&size);
        field(&h,name,strlen(name)); field(&h,value,size); free(value);
    }
    free_names(&names); hash_end(&h,out);
}
static struct statx stat_entry(int fd,const char *path) {
    struct statx s={0};
    int flags=AT_SYMLINK_NOFOLLOW | (*path ? 0 : AT_EMPTY_PATH);
    if(statx(fd,path,flags,STATX_BASIC_STATS|MOUNT_MASK,&s)) err(path);
    unsigned need=(STATX_BASIC_STATS & ~STATX_BLOCKS & ~STATX_ATIME)|MOUNT_MASK;
    if((s.stx_mask&need)!=need) fail("incomplete kernel statx result",path);
    return s;
}
static uint64_t mount_number(const struct statx *s) {
    /* mount ID lives at offset 144 in the Linux statx ABI, including musl 1.2.5. */
    uint64_t value;
    memcpy(&value,(const unsigned char*)s+144,sizeof(value));
    return value;
}
static uint64_t device(unsigned ma,unsigned mi) { return ((uint64_t)ma<<32)|mi; }
typedef struct {
    uint64_t dev,ino,mount,rdev,size;
    int64_t mt,ct;
    uint32_t mn,cn,mode,uid,gid,links;
    unsigned char bytes[32],attrs[32];
} Meta;
static int same_id(struct statx *a,struct statx *b) {
    return a->stx_ino==b->stx_ino && a->stx_dev_major==b->stx_dev_major &&
       a->stx_dev_minor==b->stx_dev_minor && mount_number(a)==mount_number(b) &&
       a->stx_mode==b->stx_mode && a->stx_ctime.tv_sec==b->stx_ctime.tv_sec &&
       a->stx_ctime.tv_nsec==b->stx_ctime.tv_nsec;
}
static void write_all(int fd,const void *data,size_t n) {
    const unsigned char *p=data;
    while(n) {
        ssize_t w=write(fd,p,n); if(w<=0) err("write");
        n-=w; p+=w;
    }
}
static void file_bytes(const char *p,struct statx *s,unsigned char out[32],int dest) {
    int fd=open(p,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK); if(fd<0) err(p);
    struct statx check=stat_entry(fd,"");
    if(!S_ISREG(check.stx_mode)||!same_id(s,&check)) fail("regular file changed at open",p);
    unsigned char buf[65536]; ssize_t n; Hash h=hash_init();
    while((n=read(fd,buf,sizeof(buf)))>0) { hash_add(&h,buf,n); if(dest>=0) write_all(dest,buf,n); }
    if(n<0 || close(fd)) err(p);
    hash_end(&h,out);
}
static Meta inspect(const char *p,struct statx s) {
    Meta m={0};
    m.dev=device(s.stx_dev_major,s.stx_dev_minor);m.ino=s.stx_ino;m.mount=mount_number(&s);
    m.rdev=device(s.stx_rdev_major,s.stx_rdev_minor);m.links=s.stx_nlink;
    m.mt=s.stx_mtime.tv_sec;m.mn=s.stx_mtime.tv_nsec;m.ct=s.stx_ctime.tv_sec;m.cn=s.stx_ctime.tv_nsec;
    m.mode=s.stx_mode;m.uid=s.stx_uid;m.gid=s.stx_gid;
    if(S_ISREG(m.mode)) { m.size=s.stx_size; file_bytes(p,&s,m.bytes,-1); }
    else if(S_ISLNK(m.mode)) {
        char buf[PATH_MAX+1]; ssize_t n=readlink(p,buf,sizeof(buf));
        if(n<0 || (size_t)n==sizeof(buf)) err(p);
        Hash h=hash_init(); hash_add(&h,buf,n); hash_end(&h,m.bytes); m.size=n;
    } else if(!(S_ISDIR(m.mode)||S_ISCHR(m.mode)||S_ISBLK(m.mode)||S_ISFIFO(m.mode)))
        fail("unsupported tree entry type",p);
    attrs_hash(p,m.attrs);
    struct statx end=stat_entry(AT_FDCWD,p);
    if(!same_id(&s,&end)) fail("changed during inspection",p);
    return m;
}
typedef struct { char *name; Meta m; size_t group; } Node;
typedef struct { Node *v; size_t n,cap; } Tree;
static Node *add(Tree *t,const char *name,Meta m) {
    if(t->n>=MAX_NODES || strlen(name)>=PATH_MAX) fail("inventory limit",name);
    if(t->n==t->cap) {
        t->cap=t->cap?2*t->cap:64; t->v=realloc(t->v,t->cap*sizeof(Node)); if(!t->v) err(name);
    }
    Node *node=&t->v[t->n++];
    node->name=strdup(name); if(!node->name) err(name);
    node->m=m; node->group=SIZE_MAX; return node;
}
static int node_name(const void *x,const void *y) { return strcmp(((Node*)x)->name,((Node*)y)->name); }
static int node_inode(const void *x,const void *y) {
    Node *a=*(Node *const*)x, *b=*(Node *const*)y;
    if(a->m.ino!=b->m.ino) return a->m.ino<b->m.ino?-1:1;
    return strcmp(a->name,b->name);
}
static void index_tree(Tree *t) {
    qsort(t->v,t->n,sizeof(Node),node_name);
    Node **files=allocate(sizeof(Node*)*t->n); size_t n=0,white_groups=0;
    for(size_t i=0;i<t->n;i++) if(!S_ISDIR(t->v[i].m.mode)) files[n++]=&t->v[i];
    qsort(files,n,sizeof(Node*),node_inode);
    for(size_t i=0;i<n;) {
        size_t j=i+1; Node *first=files[i];
        while(j<n && files[j]->m.ino==first->m.ino) j++;
        int wh=S_ISCHR(first->m.mode)&&!first->m.rdev;
        if(wh) {if(j-i!=20) fail("whiteout link count",first->name);white_groups++;}
        if(j-i>1 && !wh && !S_ISREG(first->m.mode)) fail("unsupported hard links",first->name);
        for(size_t k=i;k<j;k++) {
            if(files[k]->m.links!=j-i || files[k]->m.dev!=first->m.dev ||
               files[k]->m.mode!=first->m.mode || files[k]->m.rdev!=first->m.rdev)
                fail("link topology or device",files[k]->name);
            files[k]->group=(size_t)(first-t->v);
        }
        i=j;
    }
    if(white_groups!=1) fail("expected one group of twenty 0:0 whiteouts","inventory");
    free(files);
}
static void walk(Tree *t,const char *root,const char *rel,const char *skip,uint64_t mount,int internal) {
    char *p=*rel?join(root,rel):strdup(root);
    struct statx before=stat_entry(AT_FDCWD,p);
    if(mount_number(&before)!=mount) fail("nested or replaced mount",p);
    if(skip && !strcmp(rel,skip)) { free(p); return; }
    if(!strcmp(rel,"lost+found")) {
        if(internal||!S_ISDIR(before.stx_mode)) fail("unexpected lost+found",p);
        Names entries=names_dir(p); if(entries.n) fail("nonempty lost+found",p); free_names(&entries);
    } else {
        add(t,rel,inspect(p,before));
        if(S_ISDIR(before.stx_mode)) {
            Names entries=names_dir(p);
            for(size_t i=0;i<entries.n;i++) {
                char *child=join(rel,entries.items[i]);
                if(!strcmp(rel,"work")) {
                    if(!internal||strcmp(entries.items[i],"work")) fail("active overlay work area",p);
                    char *scratch=join(root,child);
                    struct statx st=stat_entry(AT_FDCWD,scratch);
                    if(!S_ISDIR(st.stx_mode)||mount_number(&st)!=mount) fail("invalid work directory",scratch);
                    Names nested=names_dir(scratch); if(nested.n) fail("nonempty kernel scratch",scratch);
                    free_names(&nested); free(scratch);
                } else walk(t,root,child,skip,mount,internal);
                free(child);
            }
            free_names(&entries);
        }
    }
    struct statx end=stat_entry(AT_FDCWD,p);
    if(!same_id(&before,&end)) fail("tree changed during walk",p);
    free(p);
}
static Node *lookup(Tree *t,const char *key) {
    Node tmp={.name=(char*)key}; return bsearch(&tmp,t->v,t->n,sizeof(Node),node_name);
}
static void save_tree(const char *root,const char *out,const char *skip) {
    int internal=!strcmp(root,INTERNAL);
    if(!internal && strcmp(root,EXTERNAL)) fail("unexpected tree root",root);
    /* The caller holds cwd on this store while it checks mountinfo. Relative
     * traversal stays on that mount if another mount covers the absolute path. */
    Tree t={0}; struct statx s=stat_entry(AT_FDCWD,".");
    struct statx absolute=stat_entry(AT_FDCWD,root);
    if(!S_ISDIR(s.stx_mode)||!same_id(&s,&absolute)) fail("scan cwd or epoch differs",root);
    if(skip) {
        size_t n=strlen(root);
        if(strncmp(root,skip,n)||skip[n]!='/'||!skip[n+1]) fail("invalid temporary exclusion",skip);
        skip+=n+1;
    }
    walk(&t,".","",skip,mount_number(&s),internal); index_tree(&t);
    absolute=stat_entry(AT_FDCWD,root);
    if(!same_id(&s,&absolute)) fail("mount root changed during scan",root);
    const char *required[]={"upper","work",R,CONFIG};
    for(size_t i=0;i<4;i++) {
        Node *v=lookup(&t,required[i]); if(!v||!S_ISDIR(v->m.mode)) fail("missing directory",required[i]);
    }
    const char *work="/tmp/wilko-r009-work/";
    if(strncmp(out,work,strlen(work)) || strchr(out+strlen(work),'/') || out[strlen(work)]=='.')
        fail("inventory output must be a new private work file",out);
    int fd=open(out,O_CREAT|O_EXCL|O_NOFOLLOW|O_WRONLY|O_CLOEXEC,0600); if(fd<0) err(out);
    FILE *f=fdopen(fd,"wb"); if(!f) err(out);
    for(size_t i=0;i<t.n;i++) {
        Node *v=&t.v[i]; uint32_t len=strlen(v->name)+1;
        if(fwrite(&len,sizeof(len),1,f)!=1 || fwrite(v->name,len,1,f)!=1 ||
            fwrite(&v->m,sizeof(Meta),1,f)!=1) err(out);
    }
    if(fclose(f)) err(out);
}
static Tree load_tree(const char *file) {
    Tree t={0}; FILE *f=fopen(file,"rb"); if(!f) err(file);
    uint32_t len; char name[PATH_MAX+1]; Meta m;
    for(;;) {
        size_t n=fread(&len,1,sizeof(len),f);
        if(!n && feof(f)) break;
        if(n!=sizeof(len)||!len||len>sizeof(name)||fread(name,len,1,f)!=1||
           name[len-1]||strlen(name)!=len-1||fread(&m,sizeof(m),1,f)!=1) fail("invalid inventory",file);
        add(&t,name,m);
    }
    if(ferror(f)||fclose(f)||!t.n) fail("incomplete inventory",file);
    index_tree(&t); return t;
}
static int time_equal(Meta a,Meta b) {return a.mt==b.mt && a.mn==b.mn;}
static int attrs_equal(Meta a,Meta b) {
    return a.mode==b.mode && a.uid==b.uid && a.gid==b.gid &&
        !memcmp(a.attrs,b.attrs,sizeof(a.attrs));
}
static int payload_equal(Meta a,Meta b) {
    return a.size==b.size && a.rdev==b.rdev && !memcmp(a.bytes,b.bytes,sizeof(a.bytes));
}
static int local_id(Meta a,Meta b,int reopened) {
    return a.dev==b.dev && a.ino==b.ino && (reopened || a.mount==b.mount);
}
static int ct_equal(Meta a,Meta b) {return a.ct==b.ct && a.cn==b.cn;}
static int is_archive(const char *p) {
    return !strcmp(p,A) || !strncmp(p,A "/",sizeof(A));
}
static void archive_members(Tree *tree,int want) {
    size_t count=0;
    for(size_t j=0;j<tree->n;j++) if(is_archive(tree->v[j].name)) count++;
    if(!want) {if(count) fail("pre-existing archive",A); return;}
    if(count!=5) fail("archive membership",A);
    Node *d=lookup(tree,A);
    if(!d||!S_ISDIR(d->m.mode)|| (d->m.mode&07777)!=0700) fail("archive directory",A);
    for(size_t j=0;j<4;j++) {
        char *name=join(A,records[j]); Node *v=lookup(tree,name);
        if(!v || !S_ISREG(v->m.mode) || v->m.links!=1) fail("missing or aliased archived record",name);
        free(name);
    }
}
static void cross(Tree *i,Tree *e,const char *phase) {
    const char *phases[]={"baseline","I1","E1","E2","E3","E4","I2","I3"};
    size_t n=0; while(n<8 && strcmp(phase,phases[n])) n++;
    if(n==8) fail("unknown cross-store phase",phase);
    archive_members(i,n>=1);archive_members(e,n>=2);
    for(size_t j=0;j<i->n;j++) {
        Node *a=&i->v[j], *b=lookup(e,a->name);
        if(n==1 && is_archive(a->name)) continue;
        if(!b) fail("external path missing",a->name);
        int parent=!strcmp(a->name,CONFIG) || (n && !strcmp(a->name,R));
        int change=(!strcmp(a->name,D)&&n>=3&&n<=5) || (!strcmp(a->name,F)&&n>=4&&n<=6);
        if(!attrs_equal(a->m,b->m)||(!parent&&!time_equal(a->m,b->m))||
           (!change&&!payload_equal(a->m,b->m))) fail("cross-store metadata or bytes",a->name);
        if(!S_ISDIR(a->m.mode) && (a->m.links!=b->m.links ||
            strcmp(i->v[a->group].name,e->v[b->group].name))) fail("cross-store link group",a->name);
    }
    for(size_t j=0;j<e->n;j++) if(!lookup(i,e->v[j].name)) fail("extra external path",e->v[j].name);
}
static void local(Tree *old,Tree *new,const char *op,const char *phase) {
    int stable=!strcmp(op,"stable")||!strcmp(op,"reopen");
    int before=!strcmp(op,"prepublish");
    int kind=0;
    if(!stable) {
        const char *legal[]={"I1","E1","I2","E2","I3","E3"};
        for(size_t j=0;j<6;j++) if(!strcmp(phase,legal[j])) kind=phase[1]-'0';
        if(!kind) fail("unknown mutation phase",phase);
    }
    const char *parent=kind==3?CONFIG:R;
    const char *dst=kind==3?F:D;
    for(size_t j=0;j<old->n;j++) {
        Node *a=&old->v[j], *b=lookup(new,a->name);
        if(!b) fail("lost local path",a->name);
        int change=!stable && !before && kind>=2 && !strcmp(a->name,dst);
        int par=!stable && !strcmp(a->name,parent);
        int expected_links=a->m.links+(par&&kind==1 ? 1 : 0);
        if(!attrs_equal(a->m,b->m) || (!par&&!time_equal(a->m,b->m)) ||
           (!change&&!payload_equal(a->m,b->m)) || b->m.links!=(unsigned)expected_links ||
           (!change&&!local_id(a->m,b->m,!strcmp(op,"reopen"))) ||
           (!change&&!par&&!ct_equal(a->m,b->m))) fail("local drift",a->name);
        if(change && (!S_ISREG(a->m.mode)||a->m.links!=1||b->m.dev!=a->m.dev||b->m.mount!=a->m.mount))
            fail("unexpected replacement",a->name);
    }
    for(size_t j=0;j<new->n;j++) if(!lookup(old,new->v[j].name) &&
        (kind!=1 || before || !is_archive(new->v[j].name))) fail("unplanned local addition",new->v[j].name);
    if(kind==1) {
        archive_members(old,0); archive_members(new,!before);
        if(!before) for(size_t j=0;j<4;j++) {
            char *orig=join(R,records[j]), *saved=join(A,records[j]);
            Node *a=lookup(old,orig),*b=lookup(new,saved);
            if(!a||!b||!attrs_equal(a->m,b->m)||!time_equal(a->m,b->m)||
               !payload_equal(a->m,b->m)||a->m.ino==b->m.ino) fail("archive copy differs",orig);
            free(orig); free(saved);
        }
    }
}
static Meta info_file(const char *p) {
    struct statx s=stat_entry(AT_FDCWD,p);
    if(!S_ISREG(s.stx_mode)||s.stx_nlink!=1) fail("not a standalone regular file",p);
    return inspect(p,s);
}
static int equivalent(Meta a,Meta b) {return attrs_equal(a,b)&&time_equal(a,b)&&payload_equal(a,b);}
static void verify_existing(const char *p,Meta old) {
    Meta now=info_file(p);
    if(!equivalent(old,now)||!local_id(old,now,0)||!ct_equal(old,now)) fail("file changed before publication",p);
}
static void syncfd(int fd,const char *p) {if(fsync(fd)) err(p);}
static void closefd(int fd,const char *p) {if(close(fd)) err(p);}
static void copy_meta(const char *src,const char *p,int fd,struct statx *s) {
    if(fchown(fd,s->stx_uid,s->stx_gid)||fchmod(fd,s->stx_mode&07777)) err(p);
    Names old=names_attr(p), names=names_attr(src);
    for(size_t i=0;i<old.n;i++) {
        if(!bsearch(&old.items[i],names.items,names.n,sizeof(char *),by_name) &&
           fremovexattr(fd,old.items[i])) err(p);
    }
    for(size_t i=0;i<names.n;i++) {
        size_t size; unsigned char *v=read_attr(src,names.items[i],&size);
        if(fsetxattr(fd,names.items[i],v,size,0)) err(p);
        free(v);
    }
    struct timespec times[]={{.tv_nsec=UTIME_OMIT},{.tv_sec=s->stx_mtime.tv_sec,.tv_nsec=s->stx_mtime.tv_nsec}};
    if(futimens(fd,times)) err(p);
    free_names(&old); free_names(&names);
}
static Meta copy_file(const char *src,const char *model,const char *p,int fd) {
    Meta expected=info_file(model), content=info_file(src);
    struct statx s=stat_entry(AT_FDCWD,src), templ=stat_entry(AT_FDCWD,model);
    unsigned char hash[32]; file_bytes(src,&s,hash,fd);
    if(memcmp(hash,content.bytes,32)) fail("copy source drift",src);
    copy_meta(model,p,fd,&templ); syncfd(fd,p); closefd(fd,p);
    expected.size=content.size; memcpy(expected.bytes,content.bytes,32);
    Meta actual=info_file(p);
    if(!equivalent(expected,actual)) fail("temporary readback differs",p);
    return actual;
}
static void callback(const char *exe,const char *p) {
    if(strcmp(exe,CALLBACK)) fail("unexpected verification callback",exe);
    pid_t pid=fork(); if(pid<0) err(exe);
    if(!pid) {execl(exe,exe,p,(char*)0); _exit(127);}
    int st; if(waitpid(pid,&st,0)!=pid||!WIFEXITED(st)||WEXITSTATUS(st)!=0) fail("prepublication verification",p);
}
static void event(const char *action,const char *dst,const char *point) {
    printf("FSOPS %s %s %s\n",action,dst,point); if(fflush(stdout)) err("transcript");
}
static char *parent_path(const char *p) {
    char *parent=strdup(p); if(!parent) err(p);
    char *slash=strrchr(parent,'/'); if(!slash||slash==parent) fail("unexpected parent",p);
    *slash=0; return parent;
}
static int open_directory(const char *p) {
    int fd=open(p,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC); if(fd<0) err(p);
    return fd;
}
static void pinned_dir(int fd,const char *path) {
    struct statx a=stat_entry(fd,""),b=stat_entry(AT_FDCWD,path);
    if(!same_id(&a,&b) || !S_ISDIR(a.stx_mode)) fail("directory identity changed",path);
}
static const char *leaf(const char *p) {return strrchr(p,'/')+1;}
/* Pin the directory before checking the kernel mount table. Keep it as cwd
 * for every temp write, even if a mount is moved while a check is running. */
static int enter_parent(const char *parent,const char *cb) {
    int dir=open_directory(parent);
    callback(cb,"--mount-only"); pinned_dir(dir,parent);
    if(fchdir(dir)) err(parent);
    return dir;
}
static void supervise(void) {
    pid_t parent=getppid();
    if(parent<=1 || prctl(PR_SET_PDEATHSIG,SIGKILL) || getppid()!=parent)
        fail("publisher lost supervising shell","parent");
}
static int permitted(const char *p,const char *relative) {
    char *external=join(EXTERNAL "/upper",relative);
    int ok=(*p=='/' && !strcmp(p+1,relative)) || !strcmp(p,external);
    free(external); return ok;
}
static void replace(const char *dst,const char *src,const char *cb) {
    supervise();
    if(!((permitted(dst,"etc/config/fstab") && !strcmp(src,"/tmp/wilko-r009-work/candidate")) ||
        (permitted(dst,"etc/wilko-extroot-rollback/fstab.staged.sha256") &&
         !strcmp(src,"/tmp/wilko-r009-work/active.line")))) fail("unapproved replacement",dst);
    char *parent=parent_path(dst); int dir=enter_parent(parent,cb);
    const char *entry=leaf(dst);
    Meta before=info_file(entry);
    char tmp[]=".r009-file-XXXXXX";
    int fd=mkstemp(tmp); if(fd<0) err(tmp);
    Meta staged=copy_file(src,entry,tmp,fd);
    char *absolute=join(parent,tmp);
    event("replace",dst,"prepared"); callback(cb,absolute);
    pinned_dir(dir,parent); verify_existing(entry,before); verify_existing(tmp,staged);
    if(renameat(dir,tmp,dir,entry)) err(dst);
    event("replace",dst,"renamed");
    syncfd(dir,parent); pinned_dir(dir,parent);
    Meta actual=info_file(entry);
    if(!equivalent(staged,actual)||!local_id(staged,actual,0)) fail("published readback",dst);
    event("replace",dst,"durable"); closefd(dir,parent); free(absolute); free(parent);
}
static void check_archive_files(const char *dir,const Meta *snap,int identity) {
    Names files=names_dir(dir); if(files.n!=4) fail("archive membership drift",dir);
    for(size_t i=0;i<4;i++) {
        char *p=join(dir,records[i]); Meta actual=info_file(p);
        if(!equivalent(actual,snap[i]) || (identity&&(!local_id(actual,snap[i],0)||
            !ct_equal(actual,snap[i])))) fail("archive record drift",p);
        free(p);
    }
    free_names(&files);
}
static void archive_records(const char *r,const char *cb) {
    const char *action="archive";
    supervise();
    if(!permitted(r,"etc/wilko-extroot-rollback")) fail("unapproved archive path",r);
    int dir=enter_parent(r,cb); struct statx orig=stat_entry(dir,"");
    if((orig.stx_mode&07777)!=0700) fail("rollback directory permissions",r);
    Meta originals[4], staged[4];
    for(size_t i=0;i<4;i++) {originals[i]=info_file(records[i]);}
    Names initial=names_dir("."); if(initial.n!=4) fail("initial rollback membership",r);free_names(&initial);
    char *dst=join(r,"round-006"); char tmp[]=".r009-archive-XXXXXX";
    if(!mkdtemp(tmp)) err(tmp);
    int adir=open_directory(tmp);
    for(size_t i=0;i<4;i++) {
        const char *src=records[i]; char *p=join(tmp,records[i]);
        int fd=openat(adir,records[i],O_RDWR|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
        if(fd<0) err(p);
        staged[i]=copy_file(src,src,p,fd);
        if(i==0) event(action,dst,"partial");
        free(p);
    }
    copy_meta(".",tmp,adir,&orig); syncfd(adir,tmp);
    check_archive_files(tmp,staged,1); event(action,dst,"prepared"); char *absolute=join(r,tmp); callback(cb,absolute); free(absolute);
    pinned_dir(dir,r); pinned_dir(adir,tmp); check_archive_files(tmp,staged,1);
    struct statx sa=stat_entry(adir,"");
    Meta da=inspect(tmp,sa), dr=inspect(".",stat_entry(AT_FDCWD,"."));
    if(!attrs_equal(da,dr)||da.mt!=orig.stx_mtime.tv_sec||da.mn!=orig.stx_mtime.tv_nsec)
        fail("prepared archive directory metadata",tmp);
    for(size_t i=0;i<4;i++) {verify_existing(records[i],originals[i]);}
    if(syscall(SYS_renameat2,dir,tmp,dir,"round-006",1u)) err(dst);
    event(action,dst,"renamed"); syncfd(dir,r);
    pinned_dir(dir,r); pinned_dir(adir,"round-006"); check_archive_files("round-006",staged,1);
    event(action,dst,"durable"); closefd(adir,dst); closefd(dir,r); free(dst);
}
int main(int argc,char **v) {
    if(argc<2) fail("missing operation","usage");
    const char *op=v[1];
    if(!strcmp(op,"tree") && (argc==4||argc==5)) save_tree(v[2],v[3],argc==5?v[4]:NULL);
    else if(!strcmp(op,"compare") && argc==5) {Tree a=load_tree(v[2]),b=load_tree(v[3]);cross(&a,&b,v[4]);}
    else if(((!strcmp(op,"stable")||!strcmp(op,"reopen"))&&argc==4) ||
            ((!strcmp(op,"transition")||!strcmp(op,"prepublish"))&&argc==5)) {
        Tree a=load_tree(v[2]),b=load_tree(v[3]);local(&a,&b,op,argc==5?v[4]:"");
    } else if(!strcmp(op,"same")&&argc==4) {
        if(!equivalent(info_file(v[2]),info_file(v[3]))) fail("file metadata or bytes differ",v[2]);
    } else if(!strcmp(op,"archive")&&argc==4) archive_records(v[2],v[3]);
    else if(!strcmp(op,"replace")&&argc==5) replace(v[2],v[3],v[4]);
    else fail("unrecognized operation or arguments",op);
    return 0;
}
