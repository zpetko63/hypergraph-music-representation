/* Compile-time shim for dynamic_graphlets/src/count_tmp_graphlets.cpp (left unmodified).

   The counter reads its 5 positional arguments from argv[1..5] and then calls
   getopt() for "-g <orbit file>", "-t", ... placed after them. That only works
   with GNU getopt (Linux), which skips over positional arguments. BSD getopt
   (macOS) stops at the first positional argument, so every option is silently
   ignored and no GDV file is written.

   This header is force-included (c++ -include compat/gnu_getopt.h). It also
   provides the missing #include <unistd.h>, and makes getopt() skip
   positional arguments before each call, as GNU getopt does. On Linux it changes
   nothing that GNU getopt would not already do.
*/
#ifndef HGMUSIC_GNU_GETOPT_SHIM_H
#define HGMUSIC_GNU_GETOPT_SHIM_H

#include <unistd.h>

static int hgmusic_gnu_style_getopt(int argc, char *const argv[], const char *optstring) {
    while (optind < argc && (argv[optind][0] != '-' || argv[optind][1] == '\0'))
        ++optind;
    return getopt(argc, argv, optstring);
}

#define getopt hgmusic_gnu_style_getopt

#endif
