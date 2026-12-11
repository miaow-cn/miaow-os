# SPDX-FileCopyrightText: 2026 miaow <guoyr_2013@hotmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later

# Print a Kbuild-style quiet line, then run the build command.
# Usage: sh build-output.sh SOURCE_DIR BINARY_DIR COMMAND...

srcdir=$(realpath -m -- "$1")
objdir=$(realpath -m -- "$2")
shift 2

relative() {
	path=$(realpath -m -- "$1")
	case $path in
	"$objdir"/*) path=${path#"$objdir"/} ;;
	"$srcdir"/*) path=${path#"$srcdir"/} ;;
	esac
	printf '%s' "$path"
}

tag=
target=
compile=
preprocess=
previous=
for arg; do
	case $previous in
	-o) target=$arg ;;
	-c) compile=$arg ;;
	esac
	case $arg in
	-E) preprocess=1 ;;
	esac
	previous=$arg
done

case $1 in
*objcopy)
	tag=OBJCOPY
	for arg; do target=$arg; done
	;;
*)
	if [ -n "$compile" ]; then
		case $compile in
		*.S | *.s) tag=AS ;;
		*) tag=CC ;;
		esac
		target=$(relative "$compile")
		target=${target%.*}.o
	elif [ -n "$preprocess" ]; then
		case $target in *.ld | *.lds) tag=LDS ;; esac
	elif [ -n "$target" ]; then
		tag=LD
	fi
	;;
esac

if [ -n "$tag" ]; then
	[ "$tag" = AS ] || [ "$tag" = CC ] || target=$(relative "$target")
	printf '  %-7s %s\n' "$tag" "$target"
fi
exec "$@"
