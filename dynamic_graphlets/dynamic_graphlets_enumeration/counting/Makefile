cppfilename=count_tmp_graphlets

all: count_serial count_parallel gdvs

count_serial: ${cppfilename}.cpp
	g++ -o ${cppfilename} ${cppfilename}.cpp -O2

count_parallel: ${cppfilename}.cpp
	g++ -o ${cppfilename}_openmp ${cppfilename}.cpp -O2 -fopenmp
    
gdvs: gdvs_dynamics.cpp
	g++ -o gdvs_dynamics gdvs_dynamics.cpp -O2

clean:
	@- /bin/rm -fv ${cppfilename} ${cppfilename}_openmp gdvs_dynamics