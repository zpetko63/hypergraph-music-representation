set term postscript landscape enhanced color solid 'Helvetica' 17
set title "%(title)s" font ",28"
set output "%(output_file)s.eps"
set xlabel "%(x_label)s" font ",28"
set ylabel "%(y_label)s" font ",28"
plot [%(x_min)s:%(x_max)s][%(y_min)s:%(y_max)s] "%(input_file)s" using ($%(x_col)s):($%(y_col)s) notitle with points