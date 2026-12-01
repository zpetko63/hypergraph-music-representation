set title "%(title)s"
set xlabel "%(x_label)s"
set ylabel "%(y_label)s"
set key below

set xrange [0:1]
set yrange [0:1]

#set style increment user
#set style line 1 linecolor rgb "dark-violet" lw 2
#set style line 2 linecolor rgb "#009e73" lw 2
#set style line 3 linecolor rgb "#56b4e9" lw 2
#set style line 4 linecolor rgb "#e69f00" lw 2
#set style line 5 linecolor rgb "#f0e442" lw 2
#set style line 6 linecolor rgb "#0072b2" lw 2
#set style line 7 linecolor rgb "#e51e10" lw 2
#set style line 8 linecolor rgb "black" lw 2
#set style line 9 linecolor rgb "gray50" lw 2


set term postscript landscape enhanced color solid font ",20"
set output "%(output_file)s.eps"

plot %(input_description)s