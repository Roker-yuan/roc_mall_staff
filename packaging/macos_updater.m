// This process stays alive after AppKit exits. Never signal or kill the host.
#import <AppKit/AppKit.h>
#include <signal.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>

static BOOL launch(NSString *path) {
    NSTask *task = [NSTask new];
    task.executableURL = [NSURL fileURLWithPath:@"/usr/bin/open"];
    task.arguments = @[path];
    if (![task launchAndReturnError:nil]) return NO;
    [task waitUntilExit];
    return task.terminationStatus == 0;
}

static int failed(NSString *message) {
    [NSApplication sharedApplication];
    [NSApp activateIgnoringOtherApps:YES];
    NSAlert *alert = [NSAlert new];
    alert.messageText = @"ZHERON 更新未完成";
    alert.informativeText = message;
    [alert runModal];
    return 1;
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc != 4) return 2;
        pid_t parent = atoi(argv[1]);
        if (parent <= 1 || getppid() != parent) return 2;
        NSString *target = [NSString stringWithUTF8String:argv[2]];
        NSString *stage = [NSString stringWithUTF8String:argv[3]];
        NSString *candidate = [stage stringByAppendingPathComponent:@"ZHERON.app"];
        NSString *helper = [target stringByAppendingPathComponent:@"Contents/Helpers/ZheronUpdater"];
        NSString *running = NSProcessInfo.processInfo.arguments.firstObject.stringByResolvingSymlinksInPath;
        if (![helper.stringByResolvingSymlinksInPath isEqualToString:running] ||
            ![stage.lastPathComponent hasPrefix:@".zheron-update-"] ||
            ![stage.stringByDeletingLastPathComponent isEqualToString:target.stringByDeletingLastPathComponent])
            return 2;
        struct stat before, after;
        const char *current = target.fileSystemRepresentation;
        const char *next = candidate.fileSystemRepresentation;
        if (lstat(current, &before) || !S_ISDIR(before.st_mode) ||
            lstat(next, &after) || !S_ISDIR(after.st_mode)) return 2;
        puts("ready");
        fflush(stdout);
        // A cancelled install closes the pipe without sending the go-ahead.
        if (getchar() != 'Y') return 2;
        for (int i = 0; i < 300 && kill(parent, 0) == 0; i++) usleep(100000);
        NSFileManager *fm = NSFileManager.defaultManager;
        if (kill(parent, 0) == 0 || errno != ESRCH) {
            [fm removeItemAtPath:stage error:NULL];
            return failed(@"ZHERON 尚未退出，已取消替换。请保存工作后重试。");
        }
        struct stat a, b;
        if (lstat(current, &a) || lstat(next, &b) ||
            a.st_ino != before.st_ino || b.st_ino != after.st_ino ||
            a.st_dev != before.st_dev || b.st_dev != after.st_dev)
            return failed(@"应用位置已变化，已取消替换。");
        if (renamex_np(current, next, RENAME_SWAP) != 0) {
            [fm removeItemAtPath:stage error:NULL];
            launch(target);
            return failed(@"无法替换应用。请检查应用目录的写入权限后重试。");
        }
        if (!launch(target)) {
            if (renamex_np(current, next, RENAME_SWAP) != 0)
                return failed([@"无法自动恢复，请从这里取回原应用：" stringByAppendingString:candidate]);
            launch(target);
            [fm removeItemAtPath:stage error:NULL];
            return failed(@"系统无法打开新版，已恢复原应用。");
        }
        [fm removeItemAtPath:stage error:NULL];
        return 0;
    }
}
