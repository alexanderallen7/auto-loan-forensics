# Reads and writes the column files that pass between Python and R: every value of the first column, then
# every value of the second, and so on. Whole numbers take four bytes and so do decimals.

read_columns <- function(path, names, rows, what = "integer") {
  file <- file(path, "rb")
  on.exit(close(file))
  out <- lapply(names, function(name) readBin(file, what, rows, size = 4L, endian = "little"))
  names(out) <- names
  stopifnot(all(lengths(out) == rows), length(readBin(file, "raw", 1L)) == 0L)
  out
}

write_columns <- function(path, columns) {
  file <- file(path, "wb")
  on.exit(close(file))
  for (column in columns) writeBin(column, file, size = 4L, endian = "little")
}

# The folder a script sits in, so that it can read the other files here.
here <- function() {
  given <- grep("^--file=", commandArgs(FALSE), value = TRUE)
  dirname(normalizePath(sub("^--file=", "", given[1])))
}
